import logging
import time as pytime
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
from app.models.schemas import AssetType, DataStatus, Side
from app.portfolio.ledger_store import PersistentLedgerStore

IST = ZoneInfo("Asia/Kolkata")
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("stockyari-worker")


def is_nse_market_hours(now_ist: datetime) -> bool:
    if now_ist.weekday() >= 5:  # Sat/Sun
        return False
    t = now_ist.time()
    return time(9, 15) <= t <= time(15, 30)


def build_scanner_candidates(quotes: Dict[str, Any], failover: MarketDataFailoverManager) -> List[Dict[str, Any]]:
    candidates: List[Dict[str, Any]] = []
    for sym, q in quotes.items():
        if sym in ("NIFTY", "BANKNIFTY") or q.ltp <= 0:
            continue
        hist = failover.get_historical_candles(sym, interval="15m", days=5)
        candles = hist.get("candles", [])
        if len(candles) < 5:
            continue
        closes = [c["close"] for c in candles]
        ema_fast = sum(closes[-5:]) / 5.0
        ema_slow = sum(closes[-15:]) / min(len(closes), 15)
        momentum = (closes[-1] - closes[-5]) / closes[-5] if closes[-5] > 0 else 0.0
        if ema_fast > ema_slow and momentum > 0.001:
            sl = round(q.ltp * 0.992, 2)
            tgt = round(q.ltp * 1.018, 2)
            candidates.append({
                "proposal_id": f"AUTO-{sym}-{datetime.now(IST).strftime('%Y%m%d%H%M')}",
                "symbol": sym,
                "asset_type": AssetType.EQUITY_INTRADAY,
                "side": Side.BUY,
                "strategy_name": "INTRADAY_VWAP_MOMENTUM",
                "entry_price": q.ltp,
                "stop_loss": sl,
                "target_price": tgt,
                "score": round(70.0 + momentum * 1000, 2),
                "reasoning": f"EMA5 ({ema_fast:.2f}) > EMA15 ({ema_slow:.2f}), momentum +{momentum*100:.2f}%",
            })
    return candidates


def run_single_worker_tick(
    orchestrator: AutonomousOrchestrator,
    failover: MarketDataFailoverManager,
    now_ist: Optional[datetime] = None,
    is_holiday: bool = False,
) -> Dict[str, Any]:
    now = (now_ist or datetime.now(IST)).astimezone(IST)
    quotes = failover.get_quotes(DEFAULT_UNIVERSE, allow_demo_preview=True)

    # Update provider connectivity flag: only LIVE/DELAYED quotes allow autonomous entries
    any_live = any(q.status in (DataStatus.LIVE, DataStatus.DELAYED) for q in quotes.values())
    orchestrator.control.provider_connected = any_live

    summary: Dict[str, Any] = {
        "ts": now.isoformat(),
        "market_hours": is_nse_market_hours(now),
        "data_status": failover.active_data_status,
        "provider": failover.active_provider,
    }

    if is_nse_market_hours(now) and not is_holiday:
        candidates = build_scanner_candidates(quotes, failover)
        cycle_res = orchestrator.run_cycle(now, quotes, candidates, is_holiday=is_holiday)
        summary["cycle"] = cycle_res
    else:
        summary["cycle"] = {"status": "OUTSIDE_MARKET_HOURS", "exits": [], "new_orders": []}

    orchestrator.ledger.record_worker_heartbeat("stockyari-worker", "RUNNING", summary)
    return summary


def run_eod_squareoff(orchestrator: AutonomousOrchestrator, failover: MarketDataFailoverManager, now_ist: Optional[datetime] = None) -> List[str]:
    now = (now_ist or datetime.now(IST)).astimezone(IST)
    quotes = failover.get_quotes(DEFAULT_UNIVERSE, allow_demo_preview=True)
    closed = orchestrator.force_square_off_intraday(quotes, now_ist=now)
    orchestrator.notifier.send_safe(f"[STOCKYARI 15:00 IST] Intraday/Options square-off complete. Closed: {len(closed)} positions. Swing preserved.")
    return closed


def run_eod_pnl_report(orchestrator: AutonomousOrchestrator) -> bool:
    summary = orchestrator.get_portfolio_summary()
    msg = (
        f"[STOCKYARI 15:30 IST DAILY SUMMARY]\n"
        f"Equity: ₹{summary['current_equity']:,.2f}\n"
        f"Realized Net P&L: ₹{summary['realized_net_pnl']:,.2f}\n"
        f"Charges: ₹{summary['total_charges']:,.2f}\n"
        f"Win Rate: {summary['win_rate']}% | Closed: {summary['closed_count']}"
    )
    return orchestrator.notifier.send_safe(msg)


def run_post_market_learning(orchestrator: AutonomousOrchestrator) -> Dict[str, Any]:
    trades = orchestrator.ledger.get_all_trades()
    closed = [t for t in trades if t["status"] != "OPEN"]
    wins = sum(1 for t in closed if t.get("net_pnl", 0.0) > 0)
    win_rate = round((wins / len(closed)) * 100.0, 2) if closed else 0.0
    report = {"closed_trades": len(closed), "wins": wins, "win_rate": win_rate}
    orchestrator.ledger.save_state("last_learning_report", report)
    orchestrator.notifier.send_safe(
        f"[STOCKYARI 15:45 IST LEARNING REPORT]\nClosed: {len(closed)} | Wins: {wins} | Win Rate: {win_rate}%"
    )
    return report


def run_worker_forever(poll_seconds: int = 30):
    """Persistent APScheduler autonomous worker (Asia/Kolkata)."""
    ledger = PersistentLedgerStore("stockyari_v4_ledger.db")
    notifier = TelegramNotifier()
    orchestrator = AutonomousOrchestrator(ledger, notifier=notifier)
    orchestrator.recover_and_reconcile_on_restart()
    failover = MarketDataFailoverManager()

    scheduler = BlockingScheduler(timezone=IST)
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

    logger.info("StockYari V4 APScheduler Worker started (PAPER_ONLY=%s).", RISK_POLICY.EXECUTION_MODE)
    ledger.record_worker_heartbeat("stockyari-worker", "STARTED", {"mode": RISK_POLICY.EXECUTION_MODE})
    scheduler.start()


if __name__ == "__main__":
    run_worker_forever()
