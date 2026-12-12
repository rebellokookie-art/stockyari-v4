import base64
import hashlib
import hmac
import logging
import os
import struct
import time as time_module
from datetime import datetime, time
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.alerts.telegram import TelegramNotifier
from app.autonomy.orchestrator import AutonomousOrchestrator
from app.config import RISK_POLICY
from app.data.failover_manager import DEFAULT_UNIVERSE, MarketDataFailoverManager
from app.data.nse_calendar import is_nse_trading_day
from app.models.schemas import DataStatus, MarketRegime
from app.portfolio.ledger_store import PersistentLedgerStore
from app.strategies.intraday import IntradayAgent, evaluate_intraday_setup
from app.strategies.options_engine import OptionsAgent, generate_options_candidates
from app.strategies.scanner_agent import StockScannerAgent
from app.strategies.swing import SwingTradingAgent, evaluate_swing_setup

IST = ZoneInfo("Asia/Kolkata")
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("stockyari-worker")


def _generate_totp_code(secret: str, timestamp: Optional[float] = None) -> str:
    """Generate a standard 6-digit SHA1 TOTP code without persisting the secret."""
    normalized = "".join(secret.strip().upper().split())
    if not normalized:
        raise ValueError("KOTAK_TOTP_SECRET is empty.")
    padded = normalized + ("=" * ((8 - len(normalized) % 8) % 8))
    key = base64.b32decode(padded, casefold=True)
    counter = int((time_module.time() if timestamp is None else timestamp) // 30)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = int.from_bytes(digest[offset:offset + 4], "big") & 0x7FFFFFFF
    return f"{binary % 1_000_000:06d}"


def _login_kotak_from_environment(provider: Any, force: bool = False, timestamp: Optional[float] = None) -> bool:
    """Create a Kotak market-data session in the worker process using Render env secrets."""
    if provider.is_healthy() and not force:
        return True
    secret = os.getenv("KOTAK_TOTP_SECRET", "").strip()
    if not secret or not provider.is_configured():
        logger.warning("Kotak worker session not configured; set KOTAK_CONSUMER_KEY and KOTAK_TOTP_SECRET plus mobile/UCC/MPIN. Backup provider may be used.")
        return False
    try:
        code = _generate_totp_code(secret, timestamp=timestamp)
        result = provider.login_totp(totp=code)
        if not result.get("ok"):
            logger.error("Kotak worker TOTP login failed: %s", result.get("error", "unknown error"))
            return False
        logger.info("Kotak Neo worker market-data session established.")
        return True
    except Exception:
        logger.exception("Kotak worker TOTP login raised an exception.")
        return False


def is_nse_market_hours(now_ist: datetime) -> bool:
    if now_ist.weekday() >= 5:
        return False
    t = now_ist.time()
    return time(9, 15) <= t <= time(15, 30)


def _compute_nifty_change_pct(quotes: Dict[str, Any], failover: MarketDataFailoverManager) -> float:
    hist = failover.get_historical_candles("NIFTY", interval="15m", days=2)
    if hist.get("data_status") not in ("LIVE", "DELAYED"):
        return 0.0
    candles = hist.get("candles", [])
    if len(candles) >= 2 and candles[0]["close"] > 0:
        prev_close = candles[0]["close"]
        cur_close = quotes["NIFTY"].ltp if ("NIFTY" in quotes and quotes["NIFTY"].ltp > 0) else candles[-1]["close"]
        return round(((cur_close - prev_close) / prev_close) * 100.0, 2)
    return 0.0


def build_scanner_candidates(
    quotes: Dict[str, Any],
    failover: MarketDataFailoverManager,
    now_ist: Optional[datetime] = None,
    regime: MarketRegime = MarketRegime.WEAK_BULLISH,
    remaining_daily_budget: float = 3000.0,
) -> List[Dict[str, Any]]:
    now = (now_ist or datetime.now(IST)).astimezone(IST)
    candidates: List[Dict[str, Any]] = []
    options_agent = OptionsAgent()
    intraday_agent = IntradayAgent()
    swing_agent = SwingTradingAgent()

    nifty_daily = failover.get_historical_candles("NIFTY", interval="1d", days=60)
    nifty_closes = (
        [float(c["close"]) for c in nifty_daily.get("candles", [])]
        if nifty_daily.get("data_status") in ("LIVE", "DELAYED")
        else []
    )

    # 1. Options Agent (strictly from LIVE/DELAYED option chains)
    for idx_sym in ("NIFTY", "BANKNIFTY"):
        if idx_sym in quotes and quotes[idx_sym].status in (DataStatus.LIVE, DataStatus.DELAYED):
            raw_oc = failover.get_option_chain(idx_sym)
            candidates.extend(
                options_agent.analyze_chain(
                    symbol=idx_sym,
                    raw_chain=raw_oc,
                    regime=regime,
                    now_ist=now,
                    remaining_daily_budget=remaining_daily_budget,
                )
            )

    # 2. Intraday Agent & Swing Trading Agent
    for sym, q in quotes.items():
        if sym in ("NIFTY", "BANKNIFTY", "INDIAVIX") or q.ltp <= 0:
            continue
        if q.status not in (DataStatus.LIVE, DataStatus.DELAYED):
            continue

        hist = failover.get_historical_candles(sym, interval="15m", days=10)
        candles = hist.get("candles", []) if hist.get("data_status") in ("LIVE", "DELAYED") else []
        if len(candles) >= 5:
            int_cand = intraday_agent.analyze_symbol(sym, q, candles, now_ist=now)
            if int_cand:
                candidates.append(int_cand)

        swing_hist = failover.get_historical_candles(sym, interval="1d", days=60)
        sw_candles = swing_hist.get("candles", []) if swing_hist.get("data_status") in ("LIVE", "DELAYED") else []
        if len(sw_candles) >= 20 and len(nifty_closes) >= 20:
            sw_cand = swing_agent.analyze_symbol(sym, q, sw_candles, nifty_closes, now_ist=now)
            if sw_cand:
                candidates.append(sw_cand)

    return candidates


def run_single_worker_tick(
    orchestrator: AutonomousOrchestrator,
    failover: MarketDataFailoverManager,
    now_ist: Optional[datetime] = None,
    is_holiday: bool = False,
) -> Dict[str, Any]:
    now = (now_ist or datetime.now(IST)).astimezone(IST)
    is_trading_day, cal_reason = is_nse_trading_day(now)
    effective_holiday = is_holiday or (not is_trading_day)

    quotes = failover.get_quotes(DEFAULT_UNIVERSE, allow_demo_preview=True)
    any_live = any(q.status in (DataStatus.LIVE, DataStatus.DELAYED) for q in quotes.values())
    orchestrator.control.provider_connected = any_live

    summary: Dict[str, Any] = {
        "ts": now.isoformat(),
        "market_hours": is_nse_market_hours(now),
        "trading_day": not effective_holiday,
        "calendar_status": cal_reason,
        "data_status": failover.active_data_status,
        "provider": failover.active_provider,
    }

    if is_nse_market_hours(now) and not effective_holiday:
        if not any_live:
            orchestrator.supervisor.record_missed_cycle("Stock Scanner Agent", "No LIVE/DELAYED quotes available", now)
            orchestrator.notifier.send_system_failure_alert(
                "MARKET_DATA_FEED",
                f"Active provider={failover.active_provider}, status={failover.active_data_status}",
                dedup_bucket=now.strftime("%Y-%m-%d-%H"),
            )

        # Dedicated Stock Scanner Agent pass
        scanner_agent = StockScannerAgent()
        hist_map: Dict[str, Dict[str, Any]] = {}
        for sym, q in quotes.items():
            if sym not in ("NIFTY", "BANKNIFTY", "INDIAVIX") and q.status in (DataStatus.LIVE, DataStatus.DELAYED):
                hist_map[sym] = failover.get_historical_candles(sym, interval="15m", days=10)
        scanner_alerts = scanner_agent.scan(quotes, hist_map)
        orchestrator.supervisor.record_agent_run("Stock Scanner Agent", now, signals_count=len(scanner_alerts))
        for alert in scanner_alerts[:3]:
            if alert.get("quality_score", 0.0) >= scanner_agent.config.high_quality_alert_threshold:
                orchestrator.notifier.send_opportunity_alert({**alert, "ts": now.isoformat()})

        nifty_chg = _compute_nifty_change_pct(quotes, failover)
        vix_quote = quotes.get("INDIAVIX")
        vix = (
            vix_quote.ltp
            if vix_quote
            and vix_quote.status in (DataStatus.LIVE, DataStatus.DELAYED)
            and vix_quote.ltp > 0
            and vix_quote.delay_seconds <= 15.0
            else None
        )
        regime, _ok, _msg = orchestrator.research_agent.evaluate_market(quotes, nifty_chg, vix)
        candidates = build_scanner_candidates(
            quotes,
            failover,
            now_ist=now,
            regime=regime,
            remaining_daily_budget=orchestrator.risk.remaining_intraday_options_risk,
        )
        option_chains: Dict[str, Dict[str, Any]] = {}
        open_opt_syms = {t["symbol"] for t in orchestrator.ledger.get_open_trades() if t["asset_type"] == "OPTIONS"}
        for osym in open_opt_syms:
            option_chains[osym] = failover.get_option_chain(osym)

        cycle_res = orchestrator.run_cycle(
            now,
            quotes,
            candidates,
            nifty_change_pct=nifty_chg,
            vix=vix,
            is_holiday=effective_holiday,
            option_chains=option_chains,
        )
        summary["cycle"] = cycle_res
        summary["scanner_alerts_count"] = len(scanner_alerts)
    else:
        reason = cal_reason if effective_holiday else "OUTSIDE_MARKET_HOURS"
        summary["cycle"] = {"status": "OUTSIDE_TRADING_SESSION", "reason": reason, "exits": [], "new_orders": []}

    orchestrator.ledger.record_worker_heartbeat("stockyari-worker", "RUNNING", summary)
    return summary


def run_eod_squareoff(orchestrator: AutonomousOrchestrator, failover: MarketDataFailoverManager, now_ist: Optional[datetime] = None) -> List[str]:
    now = (now_ist or datetime.now(IST)).astimezone(IST)
    quotes = failover.get_quotes(DEFAULT_UNIVERSE, allow_demo_preview=False)
    option_chains = {
        t["symbol"]: failover.get_option_chain(t["symbol"])
        for t in orchestrator.ledger.get_open_trades()
        if t["asset_type"] == "OPTIONS"
    }
    closed = orchestrator.force_square_off_intraday(quotes, now_ist=now, option_chains=option_chains)
    open_swing = sum(1 for t in orchestrator.ledger.get_open_trades() if t["asset_type"] == "EQUITY_SWING")
    summary = orchestrator.get_portfolio_summary(quotes, option_chains=option_chains, balance_info=failover.get_account_balance())
    orchestrator.notifier.send_eod_squareoff_summary(
        closed_count=len(closed),
        preserved_swing_count=open_swing,
        summary=summary,
        trade_date=now.strftime("%Y-%m-%d"),
    )
    return closed


def run_eod_pnl_report(orchestrator: AutonomousOrchestrator) -> bool:
    summary = orchestrator.get_portfolio_summary()
    snap = orchestrator.supervisor.get_snapshot()
    trade_date = datetime.now(IST).strftime("%Y-%m-%d")
    return orchestrator.notifier.send_daily_performance_report(
        summary=summary,
        agent_snapshot=snap.get("agents", {}),
        trade_date=trade_date,
    )


def run_post_market_learning(orchestrator: AutonomousOrchestrator) -> Dict[str, Any]:
    trades = orchestrator.ledger.get_all_trades()
    eod_report = orchestrator.portfolio_agent.generate_eod_learning_report(trades)
    closed = [t for t in trades if t["status"] != "OPEN"]
    wins = sum(1 for t in closed if t.get("net_pnl", 0.0) > 0)
    win_rate = round((wins / len(closed)) * 100.0, 2) if closed else 0.0
    report = {
        **eod_report,
        "closed_trades": len(closed),
        "wins": wins,
        "win_rate": win_rate,
        "active_strategy_version": orchestrator.learning_engine.active_version.version,
    }
    orchestrator.ledger.save_state("last_learning_report", report)
    orchestrator.notifier.send_safe(
        f"[STOCKYARI 15:45 IST LEARNING REPORT]\nClosed: {len(closed)} | Wins: {wins} | Win Rate: {win_rate}%",
        event_type="EOD_LEARNING_REPORT",
    )
    return report


def run_worker_forever(poll_seconds: int = 30):
    """Persistent APScheduler autonomous worker (Asia/Kolkata)."""
    ledger = PersistentLedgerStore("stockyari_v4_ledger.db")
    notifier = TelegramNotifier(ledger=ledger)
    orchestrator = AutonomousOrchestrator(ledger, notifier=notifier)
    orchestrator.recover_and_reconcile_on_restart()
    failover = MarketDataFailoverManager()
    _login_kotak_from_environment(failover.kotak, force=True)

    scheduler = BlockingScheduler(timezone=IST)
    scheduler.add_job(
        lambda: _login_kotak_from_environment(failover.kotak, force=True),
        trigger=CronTrigger(day_of_week="mon-fri", hour="9,13", minute=0, timezone=IST),
        id="kotak_session_refresh",
        max_instances=1,
    )
    scheduler.add_job(
        lambda: run_single_worker_tick(orchestrator, failover),
        trigger=IntervalTrigger(seconds=poll_seconds),
        id="market_scan_heartbeat",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        lambda: run_eod_squareoff(orchestrator, failover),
        trigger=CronTrigger(day_of_week="mon-fri", hour=15, minute=0, timezone=IST),
        id="eod_1500_squareoff",
    )
    scheduler.add_job(
        lambda: run_eod_pnl_report(orchestrator),
        trigger=CronTrigger(day_of_week="mon-fri", hour=15, minute=30, timezone=IST),
        id="eod_1530_report",
    )
    scheduler.add_job(
        lambda: run_post_market_learning(orchestrator),
        trigger=CronTrigger(day_of_week="mon-fri", hour=15, minute=45, timezone=IST),
        id="eod_1545_learning",
    )

    logger.info("StockYari V4.1 APScheduler Worker started (PAPER_ONLY=%s).", RISK_POLICY.EXECUTION_MODE)
    ledger.record_worker_heartbeat("stockyari-worker", "STARTED", {"mode": RISK_POLICY.EXECUTION_MODE})
    scheduler.start()


if __name__ == "__main__":
    run_worker_forever()
