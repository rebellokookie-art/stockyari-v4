import base64
import hashlib
import hmac
import logging
import os
import signal
import struct
import time as time_module
from datetime import datetime, time, timedelta
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.alerts.telegram import TelegramNotifier
from app.autonomy.independent_agents import IndependentAgentManager
from app.autonomy.orchestrator import AutonomousOrchestrator
from app.config import APP_VERSION, RISK_POLICY
from app.data.failover_manager import CORE_BENCHMARK_SYMBOLS, MarketDataFailoverManager
from app.data.instrument_master import InstrumentMasterService
from app.data.nse_calendar import is_nse_session_open, is_nse_trading_day
from app.intelligence.fii_dii_collector import FiiDiiCollector
from app.intelligence.market_intelligence import MarketIntelligenceEngine
from app.intelligence.news_service import MarketNewsService
from app.models.schemas import AssetType, DataStatus, MarketRegime, Side
from app.portfolio.ledger_store import PersistentLedgerStore
from app.strategies.indicators import market_features
from app.strategies.strategy_suite import run_strategy_suite
from app.strategies.intraday import evaluate_intraday_setup
from app.strategies.stock_scanner import StockScannerAgent, scanner_row
from app.strategies.options_engine import generate_options_candidates
from app.strategies.swing import evaluate_swing_setup

IST = ZoneInfo("Asia/Kolkata")

# Brokers serve about one candle request per second, so each tick analyses only the page's biggest movers.
SCAN_CANDLE_LIMIT = 25
POSITION_CHECK_SECONDS = 10
INSTRUMENT_SYNC_TIME = time(8, 45)
SCANNER_STATE_KEY = "scanner_snapshot"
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
    if not provider.is_configured():
        logger.warning("Kotak worker session not configured; set KOTAK_CONSUMER_KEY (and optional TOTP/MPIN for WebSocket). Backup provider may be used.")
        return False
    if not secret:
        if hasattr(provider, "enable_market_data_only"):
            res = provider.enable_market_data_only()
            if res.get("ok"):
                logger.info("Kotak Neo consumer-key-only REST market-data mode enabled (no 2FA required).")
                return True
        logger.warning("Kotak TOTP secret missing and consumer-key-only init failed. Backup provider may be used.")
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
    return is_nse_session_open(now_ist)[0]


def _compute_nifty_change_pct(quotes: Dict[str, Any], failover: MarketDataFailoverManager) -> Optional[float]:
    benchmark = quotes.get("NIFTY")
    if not benchmark or benchmark.status not in (DataStatus.LIVE, DataStatus.DELAYED) or benchmark.ltp <= 0:
        return None
    if benchmark.change_pct is not None:
        return benchmark.change_pct
    hist = failover.get_historical_candles("NIFTY", interval="15m", days=2)
    if hist.get("data_status") not in ("LIVE", "DELAYED"):
        return None
    candles = hist.get("candles", [])
    if len(candles) >= 2 and candles[0]["close"] > 0:
        today = benchmark.received_timestamp.date().isoformat()
        prior = [c for c in candles if str(c.get("ts", ""))[:10] < today]
        # Intraday-only history: compare against the session opening bar.
        prev_close = (prior[-1] if prior else candles[0])["close"]
        if prev_close <= 0:
            return None
        cur_close = quotes["NIFTY"].ltp if ("NIFTY" in quotes and quotes["NIFTY"].ltp > 0) else candles[-1]["close"]
        return round(((cur_close - prev_close) / prev_close) * 100.0, 2)
    return None


def _today_opening_range(candles: List[Dict[str, Any]], now: datetime) -> tuple[float, float]:
    """Extract opening-range high/low from today's IST session candles (falling back only if timestamps absent)."""
    today_date = now.astimezone(IST).date()
    today_candles: List[Dict[str, Any]] = []
    has_any_ts = False
    for c in candles:
        raw_ts = c.get("timestamp") or c.get("time") or c.get("datetime")
        if not raw_ts:
            continue
        has_any_ts = True
        try:
            dt = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
            dt_ist = dt.replace(tzinfo=IST) if dt.tzinfo is None else dt.astimezone(IST)
            if dt_ist.date() == today_date:
                today_candles.append(c)
        except Exception:
            continue
    window = today_candles[:3] if today_candles else ([] if has_any_ts else candles[:3])
    if not window:
        window = candles[-3:]
    highs = [float(c["high"]) for c in window]
    lows = [float(c["low"]) for c in window]
    return max(highs), min(lows)


def build_scanner_candidates(
    quotes: Dict[str, Any],
    failover: MarketDataFailoverManager,
    now_ist: Optional[datetime] = None,
    regime: MarketRegime = MarketRegime.WEAK_BULLISH,
    remaining_daily_budget: float = 3000.0,
    scanner_rows: Optional[List[Dict[str, Any]]] = None,
    prefetched_candles: Optional[Dict[str, Dict[str, Any]]] = None,
    scan_metrics: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    now = (now_ist or datetime.now(IST)).astimezone(IST)
    candidates: List[Dict[str, Any]] = []
    now_tag = now.strftime("%Y%m%d%H%M")
    nifty_daily = failover.get_historical_candles("NIFTY", interval="1d", days=60)
    nifty_closes = (
        [float(c["close"]) for c in nifty_daily.get("candles", [])]
        if nifty_daily.get("data_status") in ("LIVE", "DELAYED")
        else []
    )

    # 1. Autonomous Defined-Risk Options Candidates (strictly from LIVE/DELAYED option chains)
    for idx_sym in ("NIFTY", "BANKNIFTY"):
        if idx_sym in quotes and quotes[idx_sym].status in (DataStatus.LIVE, DataStatus.DELAYED):
            raw_oc = failover.get_option_chain(idx_sym)
            candidates.extend(
                generate_options_candidates(
                    symbol=idx_sym,
                    raw_chain=raw_oc,
                    regime=regime,
                    now_ist=now,
                    remaining_daily_budget=remaining_daily_budget,
                )
            )

    # 2. Equity Intraday & Swing Candidates
    inst_master = getattr(failover, "instrument_master", None)
    tradable = []
    skipped_count = 0
    for sym, q in quotes.items():
        if sym in ("NIFTY", "BANKNIFTY", "INDIAVIX") or q.ltp <= 0:
            skipped_count += 1
            continue
        if q.status not in (DataStatus.LIVE, DataStatus.DELAYED) or q.delay_seconds > 15:
            skipped_count += 1
            continue
        if inst_master is not None and inst_master.has_instruments():
            inst = inst_master.get_instrument(sym)
            if inst is None or not inst.get("is_active", True) or not inst.get("is_valid", True):
                skipped_count += 1
                continue
        tradable.append((sym, q))
    tradable.sort(key=lambda item: abs(item[1].change_pct or 0.0), reverse=True)
    delivery_unsupported_sources: set[str] = set()
    evaluated_count = 0
    errors_list: List[str] = []
    batch_syms = tradable[:SCAN_CANDLE_LIMIT]
    skipped_count += max(0, len(tradable) - len(batch_syms))

    for sym, q in batch_syms:
        evaluated_count += 1
        try:
            hist = failover.get_historical_candles(sym, interval="15m", days=10)
            candles = hist.get("candles", []) if hist.get("data_status") in ("LIVE", "DELAYED") else []
            if prefetched_candles is not None and hist.get("data_status") in ("LIVE", "DELAYED"):
                prefetched_candles[sym] = hist

            if hist.get("interval", "15m") != "15m":
                candles = []
            if len(candles) >= 5:
                features = market_features(candles, q.ltp, hist["data_status"], "15m")
                if len(candles) >= 20 and not features:
                    skipped_count += 1
                    continue
                selected = run_strategy_suite(sym, features, regime)["selected"] if features else None
                closes = [c["close"] for c in candles]
                highs = [c["high"] for c in candles]
                lows = [c["low"] for c in candles]
                volumes = [int(c.get("volume", 0)) for c in candles]
                avg_vol = sum(volumes[-20:]) / max(1, min(len(volumes), 20))
                or_high, or_low = _today_opening_range(candles, now)

                intraday_setup = evaluate_intraday_setup(
                    symbol=sym,
                    closes=closes,
                    highs=highs,
                    lows=lows,
                    volumes=volumes,
                    or_high=or_high,
                    or_low=or_low,
                    avg_volume=avg_vol,
                )
                micro = MarketIntelligenceEngine().analyze_symbol_microstructure(
                    sym, q, candles, data_status=hist.get("data_status", q.status.value), now_ist=now
                )
                oflow = micro.get("order_flow") or {}
                vol_meta = micro.get("volume_analysis") or {}
                row = scanner_row(q, candles, micro) if scanner_rows is not None else None
                if row is not None and scanner_rows is not None:
                    scanner_rows.append(row)
                if selected and selected["asset_type"] == AssetType.EQUITY_INTRADAY.value:
                    candidates.append({
                        **selected, "proposal_id": f"AUTO-INT-{sym}-{now_tag}",
                        "side": Side(selected["side"]), "asset_type": AssetType.EQUITY_INTRADAY,
                        "indicators": features, "order_flow": oflow, "volume_analysis": vol_meta,
                        "score": selected["quality_score"], "reasoning": selected["reason"],
                        "proposed_risk": min(remaining_daily_budget, selected["max_risk_inr"]),
                    })
                elif intraday_setup:
                    q_score = float(intraday_setup.get("quality_score", 75))
                    candidates.append({
                        "proposal_id": f"AUTO-INT-{sym}-{now_tag}",
                        "symbol": sym,
                        "asset_type": AssetType.EQUITY_INTRADAY,
                        "side": Side(intraday_setup["side"]),
                        "strategy_name": intraday_setup["strategy_name"],
                        "entry_price": q.ltp,
                        "stop_loss": intraday_setup["stop_loss"],
                        "target_price": intraday_setup["target_price"],
                        "quality_score": q_score,
                        "score": q_score,
                        "order_flow": oflow,
                        "volume_analysis": vol_meta,
                        "indicators": features or micro.get("indicators") or {},
                        "reasoning": (
                            f"{intraday_setup['strategy_name']} RVOL={intraday_setup['rvol']} "
                            f"RSI={intraday_setup['rsi']} Flow={oflow.get('pressure', 'BALANCED')}"
                        ),
                    })
                else:
                    ema_fast = sum(closes[-5:]) / 5.0
                    ema_slow = sum(closes[-15:]) / min(len(closes), 15)
                    momentum = (closes[-1] - closes[-5]) / closes[-5] if closes[-5] > 0 else 0.0
                    if ema_fast > ema_slow and momentum > 0.001:
                        sl = round(q.ltp * 0.992, 2)
                        tgt = round(q.ltp * 1.018, 2)
                        q_score = round(min(92.0, 70.0 + momentum * 1000), 2)
                        candidates.append({
                            "proposal_id": f"AUTO-INT-{sym}-{now_tag}",
                            "symbol": sym,
                            "asset_type": AssetType.EQUITY_INTRADAY,
                            "side": Side.BUY,
                            "strategy_name": "INTRADAY_VWAP_MOMENTUM",
                            "entry_price": q.ltp,
                            "stop_loss": sl,
                            "target_price": tgt,
                            "quality_score": q_score,
                            "score": q_score,
                            "order_flow": oflow,
                            "volume_analysis": vol_meta,
                            "indicators": features or micro.get("indicators") or {},
                            "reasoning": f"EMA5 ({ema_fast:.2f}) > EMA15 ({ema_slow:.2f}), momentum +{momentum*100:.2f}%, Flow={oflow.get('pressure', 'BALANCED')}",
                        })

            if q.source in delivery_unsupported_sources:
                continue
            swing_hist = failover.get_historical_candles(sym, interval="1d", days=60)
            sw_candles = swing_hist.get("candles", []) if swing_hist.get("data_status") in ("LIVE", "DELAYED") else []
            if len(sw_candles) >= 20 and len(nifty_closes) >= 20:
                last_candle = sw_candles[-1]
                delivery_pct_raw = last_candle.get("delivery_pct", last_candle.get("delivery_percentage"))
                if delivery_pct_raw is None:
                    delivery_qty = last_candle.get("delivery_qty", last_candle.get("delivery_quantity"))
                    traded_qty = last_candle.get("volume", last_candle.get("traded_quantity"))
                    if delivery_qty is not None and traded_qty:
                        delivery_pct_raw = (float(delivery_qty) / float(traded_qty)) * 100.0

                # Delivery tracking is scoped per data source so one provider lacking delivery does not disable others.
                if delivery_pct_raw is None:
                    delivery_unsupported_sources.add(str(swing_hist.get("source") or q.source))
                    continue
                stock_base = float(sw_candles[-20]["close"])
                nifty_base = float(nifty_closes[-20])
                stock_last = float(sw_candles[-1]["close"])
                nifty_last = float(nifty_closes[-1])
                if min(stock_base, nifty_base, stock_last, nifty_last) <= 0:
                    continue
                delivery_pct = float(delivery_pct_raw)
                rs_vs_nifty = (stock_last / stock_base) / (nifty_last / nifty_base)
                sw_setup = evaluate_swing_setup(
                    symbol=sym,
                    closes=[float(c["close"]) for c in sw_candles],
                    highs=[float(c["high"]) for c in sw_candles],
                    lows=[float(c["low"]) for c in sw_candles],
                    volumes=[int(c.get("volume", 0)) for c in sw_candles],
                    delivery_pct=delivery_pct,
                    rs_vs_nifty=rs_vs_nifty,
                )
                if sw_setup:
                    sw_score = float(sw_setup.get("quality_score", 80))
                    sw_micro = MarketIntelligenceEngine().analyze_symbol_microstructure(
                        sym, q, sw_candles, data_status=swing_hist.get("data_status", q.status.value), now_ist=now
                    )
                    candidates.append({
                        "proposal_id": f"AUTO-SWG-{sym}-{now_tag}",
                        "symbol": sym,
                        "asset_type": AssetType.EQUITY_SWING,
                        "side": Side(sw_setup["side"]),
                        "strategy_name": sw_setup["strategy_name"],
                        "entry_price": q.ltp,
                        "stop_loss": sw_setup["stop_loss"],
                        "target_price": sw_setup["target_price"],
                        "quality_score": sw_score,
                        "score": sw_score,
                        "order_flow": sw_micro.get("order_flow") or {},
                        "volume_analysis": sw_micro.get("volume_analysis") or {},
                        "indicators": market_features(sw_candles, q.ltp, swing_hist["data_status"], "1d"),
                        "reasoning": f"Swing {sw_setup['strategy_name']} RS={sw_setup['rs_vs_nifty']}",
                    })
        except Exception as exc:
            errors_list.append(f"{sym}: {exc}")

    if scan_metrics is not None:
        scan_metrics.update({
            "symbols_evaluated": evaluated_count,
            "symbols_skipped": skipped_count,
            "signals_generated": len(candidates),
            "scan_errors": errors_list,
        })
    return candidates


def publish_scanner_snapshot(
    orchestrator: AutonomousOrchestrator,
    failover: MarketDataFailoverManager,
    quotes: Dict[str, Any],
    rows: List[Dict[str, Any]],
    now: datetime,
    prefetched_candles: Optional[Dict[str, Dict[str, Any]]] = None,
    scan_metrics: Optional[Dict[str, Any]] = None,
) -> None:
    """Save the scan for the API, reusing prefetched candles to protect broker API rate limits."""
    analysed = {row["symbol"]: quotes[row["symbol"]] for row in rows if row["symbol"] in quotes}
    cached = prefetched_candles or {}
    candles = {
        sym: cached.get(sym) or failover.get_historical_candles(sym, interval="15m", days=10)
        for sym in analysed
    }
    alerts = StockScannerAgent().scan_universe(analysed, candles, now_ist=now)
    for alert in alerts:
        if alert.get("quality_score", 0) >= 80:
            orchestrator.notifier.send_opportunity_alert(alert)
    previous = orchestrator.ledger.load_state(SCANNER_STATE_KEY) or {}
    oldest = (now - timedelta(minutes=15)).isoformat()
    kept = [r for r in previous.get("setups", []) if r["symbol"] not in analysed and r["scanned_at"] >= oldest]
    payload: Dict[str, Any] = {
        "generated_at": now.isoformat(),
        "setups": [*rows, *kept][:100],
        "alerts": alerts[:20],
    }
    if scan_metrics is not None:
        payload["scan_metrics"] = scan_metrics
    orchestrator.ledger.save_state(SCANNER_STATE_KEY, payload)


def _reprice_candidates(candidates: List[Dict[str, Any]], quotes: Dict[str, Any], now: datetime) -> List[Dict[str, Any]]:
    """Move equity entries to the current price; the scan that found them may have taken a minute."""
    current = []
    for cand in candidates:
        if cand["asset_type"] != AssetType.OPTIONS:
            quote = quotes.get(cand["symbol"])
            if quote is None or not quote.executable_at(cand["symbol"], now, RISK_POLICY.MAX_DATA_STALENESS_SECONDS):
                continue
            cand["entry_price"] = quote.ltp
            direction = 1 if cand["side"] == Side.BUY else -1
            reward = (cand["target_price"] - quote.ltp) * direction
            risk = (quote.ltp - cand["stop_loss"]) * direction
            if risk <= 0 or reward < risk:
                continue  # the move has already happened, or already failed
        current.append(cand)
    return current


def run_position_monitor(
    orchestrator: AutonomousOrchestrator, failover: MarketDataFailoverManager, now_ist: Optional[datetime] = None
) -> List[str]:
    """Check stops and targets between scans, which can take a minute because candles are rate-limited."""
    now = (now_ist or datetime.now(IST)).astimezone(IST)
    if not is_nse_market_hours(now) or not is_nse_trading_day(now)[0] or not orchestrator.ledger.check_health():
        return []
    open_syms = list(dict.fromkeys(t["symbol"] for t in orchestrator.ledger.get_open_trades()))
    if not open_syms:
        return []
    quotes = failover.get_quotes_batch(open_syms)
    return orchestrator._monitor_open_positions(now_ist or datetime.now(IST), quotes)


def sync_missing_instruments(master: InstrumentMasterService, now_ist: Optional[datetime] = None) -> List[str]:
    """Sync the segments that lack today's catalogue; a failed or missed 08:45 sync is retried this way."""
    now = (now_ist or datetime.now(IST)).astimezone(IST)
    due = datetime.combine(now.date(), INSTRUMENT_SYNC_TIME, tzinfo=IST)
    if master.has_instruments() and (now < due or now.weekday() >= 5):
        return []
    missing = master.segments_not_synced_since(due if now >= due else now)
    if missing:
        master.sync_all(segments=missing)
    return missing


def _fetch_quotes_batch(
    failover: MarketDataFailoverManager,
    symbols: List[str],
    now_ist: datetime,
    allow_demo_preview: bool = False,
    batch_size: int = 50,
) -> Dict[str, Any]:
    import inspect

    fn = failover.get_quotes_batch
    try:
        params = inspect.signature(fn).parameters
        if "now_ist" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
            return fn(symbols, allow_demo_preview=allow_demo_preview, batch_size=batch_size, now_ist=now_ist)
    except (TypeError, ValueError):
        pass
    return fn(symbols, allow_demo_preview=allow_demo_preview, batch_size=batch_size)


def run_single_worker_tick(
    orchestrator: AutonomousOrchestrator,
    failover: MarketDataFailoverManager,
    now_ist: Optional[datetime] = None,
    is_holiday: bool = False,
) -> Dict[str, Any]:
    now = (now_ist or datetime.now(IST)).astimezone(IST)
    is_trading_day, cal_reason = is_nse_trading_day(now)
    effective_holiday = is_holiday or (not is_trading_day)

    if not orchestrator.ledger.check_health():
        return {"cycle": {"status": "BLOCKED", "reason": "Database unavailable.", "exits": [], "new_orders": []}}
    failover.sync_shared_sessions()
    orchestrator.refresh_risk(now)
    open_syms = [t["symbol"] for t in orchestrator.ledger.get_open_trades()]
    priority_syms = list(dict.fromkeys([*CORE_BENCHMARK_SYMBOLS, *open_syms]))
    priority_quotes = _fetch_quotes_batch(failover, priority_syms, now, allow_demo_preview=False, batch_size=50)

    # Run deterministic open-position stop-loss / target monitoring FIRST before full discovery scan
    priority_exits: List[str] = []
    if is_nse_market_hours(now) and not effective_holiday and open_syms:
        priority_exits = orchestrator._monitor_open_positions(now_ist or datetime.now(IST), priority_quotes)

    # Rotate bounded pages instead of repeatedly scanning the first 60 symbols.
    cursor = orchestrator.ledger.load_state("scan_cursor") or {}
    offset = int(cursor.get("offset", 0))
    dynamic_syms = failover.get_active_universe(limit=60, offset=offset)
    if not dynamic_syms and offset:
        offset = 0
        dynamic_syms = failover.get_active_universe(limit=60)
    if dynamic_syms and is_nse_market_hours(now) and not effective_holiday:
        orchestrator.ledger.save_state("scan_cursor", {"offset": offset + 60 if len(dynamic_syms) == 60 else 0})
    non_priority_syms = [s for s in dynamic_syms if s not in priority_quotes]
    scan_cursor = int(getattr(orchestrator, "_scan_cursor", 0) or 0)
    if non_priority_syms:
        scan_cursor %= len(non_priority_syms)
        scan_count = min(60, len(non_priority_syms))
        remaining_scan_syms = [
            non_priority_syms[(scan_cursor + offset) % len(non_priority_syms)]
            for offset in range(scan_count)
        ]
        orchestrator._scan_cursor = (scan_cursor + scan_count) % len(non_priority_syms)
    else:
        remaining_scan_syms = []
        orchestrator._scan_cursor = 0
    quotes = dict(priority_quotes)
    if remaining_scan_syms:
        quotes.update(_fetch_quotes_batch(failover, remaining_scan_syms, now, allow_demo_preview=False, batch_size=50))
    orchestrator.update_market_breadth(quotes)
    scan_syms = list(dict.fromkeys([*priority_syms, *remaining_scan_syms]))
    if failover.instrument_master is not None:
        orchestrator.control.instrument_master_valid = failover.instrument_master.has_instruments()
    any_live = any(q.status in (DataStatus.LIVE, DataStatus.DELAYED) for q in quotes.values())
    orchestrator.control.provider_connected = any_live

    summary: Dict[str, Any] = {
        "ts": now.isoformat(),
        "market_hours": is_nse_market_hours(now),
        "trading_day": not effective_holiday,
        "calendar_status": cal_reason,
        "data_status": failover.active_data_status,
        "provider": failover.active_provider,
        "universe_size": len(scan_syms),
        "specialist_agents_count": len(orchestrator.specialist_orchestrator.agents),
    }

    t_scan_start = datetime.now(IST)
    scan_metrics: Dict[str, Any] = {
        "scan_started_at": t_scan_start.isoformat(),
        "data_source": failover.active_provider,
        "data_status": failover.active_data_status,
        "symbols_evaluated": 0,
        "symbols_skipped": 0,
        "signals_generated": 0,
        "scan_errors": [],
    }
    prefetched_candles: Dict[str, Dict[str, Any]] = {}

    if is_nse_market_hours(now) and not effective_holiday:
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
        scanner_rows: List[Dict[str, Any]] = []
        candidates = build_scanner_candidates(
            quotes,
            failover,
            now_ist=now,
            regime=regime,
            remaining_daily_budget=orchestrator.risk.remaining_intraday_options_risk,
            scanner_rows=scanner_rows,
            prefetched_candles=prefetched_candles,
            scan_metrics=scan_metrics,
        )
        t_scan_end = datetime.now(IST)
        scan_metrics["scan_ended_at"] = t_scan_end.isoformat()
        scan_metrics["scan_duration_ms"] = round((t_scan_end - t_scan_start).total_seconds() * 1000.0, 2)
        try:
            publish_scanner_snapshot(
                orchestrator,
                failover,
                quotes,
                scanner_rows,
                now_ist or datetime.now(IST),
                prefetched_candles=prefetched_candles,
                scan_metrics=scan_metrics,
            )
        except Exception as exc:
            scan_metrics["scan_errors"].append(f"publish_snapshot: {exc}")
            logger.exception("Scanner snapshot could not be published.")
        if now_ist is None:
            # The network scan can outlast the 15-second execution window.
            symbols = list(dict.fromkeys([*priority_syms, *(c["symbol"] for c in candidates)]))
            quotes = failover.get_quotes_batch(symbols, allow_demo_preview=False, batch_size=50)
            now = datetime.now(IST)
            vix_quote = quotes.get("INDIAVIX")
            vix = vix_quote.ltp if vix_quote and vix_quote.executable_at("INDIAVIX", now, 15) else None
            candidates = _reprice_candidates(candidates, quotes, now)
        cycle_res = orchestrator.run_cycle(now, quotes, candidates, nifty_change_pct=(float(nifty_chg) if nifty_chg is not None else 0.0), vix=vix, is_holiday=effective_holiday)
        if priority_exits:
            cycle_res["exits"] = list(dict.fromkeys([*priority_exits, *(cycle_res.get("exits") or [])]))
        if any_live:
            try:
                ind_res = IndependentAgentManager(orchestrator).run_all_independent_cycles(
                    failover=failover, now_ist=now_ist, allow_new_entries=True
                )
                summary["independent_agents_cycles"] = len(ind_res.get("results", {}))
            except Exception:
                logger.exception("Independent 10-agent cycle failed.")
        summary["cycle"] = cycle_res
        summary["specialist_packets_evaluated"] = len(orchestrator.last_specialist_packets)
    else:
        reason = cal_reason if effective_holiday else "OUTSIDE_MARKET_HOURS"
        scan_metrics["scan_ended_at"] = datetime.now(IST).isoformat()
        scan_metrics["scan_duration_ms"] = 0.0
        summary["cycle"] = {"status": "OUTSIDE_TRADING_SESSION", "reason": reason, "exits": [], "new_orders": []}

    live_quotes_ts = [
        q.received_timestamp.isoformat()
        for q in quotes.values()
        if q.status in (DataStatus.LIVE, DataStatus.DELAYED) and q.ltp > 0
    ]
    if live_quotes_ts:
        summary["last_market_data_update"] = max(live_quotes_ts)
        freshness_lags = [
            max(0.0, float(q.delay_seconds))
            for q in quotes.values()
            if q.status in (DataStatus.LIVE, DataStatus.DELAYED) and q.ltp > 0
        ]
        if freshness_lags:
            scan_metrics["data_freshness_max_delay_sec"] = round(max(freshness_lags), 2)
    summary["scan_metrics"] = scan_metrics
    try:
        dash = orchestrator.build_agents_dashboard(quotes=quotes, now_ist=now)
        orchestrator.ledger.save_state("agents_dashboard_snapshot", dash)
        summary["online_agents"] = dash.get("online_agents", 0)
        summary["total_agents"] = dash.get("total_agents", 10)
    except Exception:
        pass
    orchestrator.ledger.record_worker_heartbeat("stockyari-worker", "RUNNING", summary)
    return summary


def run_eod_squareoff(orchestrator: AutonomousOrchestrator, failover: MarketDataFailoverManager, now_ist: Optional[datetime] = None) -> List[str]:
    now = (now_ist or datetime.now(IST)).astimezone(IST)
    open_syms = [t["symbol"] for t in orchestrator.ledger.get_open_trades()]
    quotes = failover.get_quotes_batch(list(dict.fromkeys([*CORE_BENCHMARK_SYMBOLS, *open_syms])), allow_demo_preview=False)
    closed = orchestrator.force_square_off_intraday(quotes, now_ist=now_ist or datetime.now(IST))
    open_swing = sum(1 for t in orchestrator.ledger.get_open_trades() if t["asset_type"] == "EQUITY_SWING")
    summary = orchestrator.get_portfolio_summary(quotes)
    orchestrator.notifier.send_eod_squareoff_summary(
        closed_count=len(closed),
        preserved_swing_count=open_swing,
        summary=summary,
        trade_date=now.strftime("%Y-%m-%d"),
    )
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
    return orchestrator.notifier.send_safe(msg, event_type="EOD_PNL_REPORT")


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
    ledger = PersistentLedgerStore(os.getenv("SQLITE_PATH", "stockyari_v4_ledger.db"))
    worker_id = f"{os.getenv('RENDER_INSTANCE_ID', 'worker')}:{os.getpid()}"
    if not ledger.try_acquire_worker_lease("stockyari-worker", worker_id, ttl_seconds=120):
        logger.warning("Another active worker holds stockyari-worker lease; exiting duplicate instance %s.", worker_id)
        return
    notifier = TelegramNotifier(ledger=ledger)
    orchestrator = AutonomousOrchestrator(ledger, notifier=notifier)
    orchestrator.recover_and_reconcile_on_restart()
    failover = MarketDataFailoverManager()
    failover.kotak.share_history_allowance(ledger)
    failover.attach_session_store(ledger)
    instrument_master = InstrumentMasterService(
        ledger.SessionLocal,
        kotak_provider=failover.kotak,
        upstox_provider=failover.upstox,
    )
    failover.set_instrument_master(instrument_master)
    if _login_kotak_from_environment(failover.kotak, force=True):
        failover.persist_kotak_session()

    def _job_instrument_sync():
        try:
            synced = sync_missing_instruments(instrument_master)
            if synced:
                logger.info("Instrument master synced: %s", ", ".join(synced))
        except Exception:
            logger.exception("Instrument master sync failed; retrying in 5 minutes.")

    _job_instrument_sync()

    def _probe_worker_broker_quotes(label: str) -> Dict[str, Any]:
        probe_syms = ("NIFTY", "BANKNIFTY", "INDIAVIX", "RELIANCE", "TCS", "HDFCBANK", "SBIN", "INFY")
        now_iso = datetime.now(IST).isoformat()
        failover.sync_shared_sessions()
        quotes = failover.get_quotes_batch(list(probe_syms), allow_demo_preview=False)
        live_count = sum(1 for q in quotes.values() if q.status in (DataStatus.LIVE, DataStatus.DELAYED))
        summary = {
            "label": label,
            "checked_at": now_iso,
            "worker_id": worker_id,
            "kotak_healthy": failover.kotak.is_healthy(),
            "kotak_session_active": failover.kotak.session_active,
            "upstox_healthy": failover.upstox.is_healthy(),
            "active_provider": failover.active_provider,
            "live_or_delayed_count": live_count,
            "total_probed": len(probe_syms),
            "session_sync": getattr(failover, "session_sync_status", {}),
            "quotes": {
                sym: {
                    "ltp": q.ltp,
                    "status": q.status.value,
                    "source": q.source,
                    "exchange_timestamp": q.exchange_timestamp.isoformat(),
                    "received_timestamp": q.received_timestamp.isoformat(),
                    "delay_seconds": round(q.delay_seconds, 2),
                }
                for sym, q in quotes.items()
            },
        }
        try:
            ledger.save_state("worker_broker_probe", summary)
        except Exception:
            logger.exception("Failed to persist worker_broker_probe.")
        return summary

    def _job_kotak_refresh():
        if _login_kotak_from_environment(failover.kotak, force=True):
            failover.persist_kotak_session()
        _probe_worker_broker_quotes("scheduled_refresh")

    _probe_worker_broker_quotes("startup")

    def _job_scan_tick():
        if not ledger.try_acquire_worker_lease("stockyari-worker", worker_id, ttl_seconds=120):
            logger.warning("Lost worker singleton lease; skipping tick on %s.", worker_id)
            return
        run_single_worker_tick(orchestrator, failover)

    scheduler = BlockingScheduler(
        timezone=IST,
        job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 30},
    )
    scheduler.add_job(
        _job_kotak_refresh,
        trigger=CronTrigger(day_of_week="mon-fri", hour="9,13", minute=0, timezone=IST),
        id="kotak_session_refresh",
        max_instances=1,
    )
    scheduler.add_job(
        _job_scan_tick,
        trigger=IntervalTrigger(seconds=poll_seconds),
        id="market_scan_heartbeat",
        next_run_time=datetime.now(IST),
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        lambda: run_position_monitor(orchestrator, failover),
        trigger=IntervalTrigger(seconds=POSITION_CHECK_SECONDS),
        id="open_position_monitor",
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

    fii_collector = FiiDiiCollector()
    news_service = MarketNewsService()

    def _job_fii_dii():
        now = datetime.now(IST)
        trading_day, _ = is_nse_trading_day(now)
        if trading_day:
            res = fii_collector.collect_and_store(ledger)
            logger.info("18:30 IST FII/DII collection result: ok=%s status=%s", res.get("ok"), res.get("status"))

    def _job_news_poll():
        now = datetime.now(IST)
        trading_day, _ = is_nse_trading_day(now)
        if trading_day and is_nse_market_hours(now):
            res = news_service.poll_and_store(ledger)  # the agents scan every listed symbol
            logger.info("Market news poll: ok=%s fetched=%s inserted=%s", res.get("ok"), res.get("fetched"), res.get("inserted"))

    scheduler.add_job(
        _job_fii_dii,
        trigger=CronTrigger(day_of_week="mon-fri", hour=18, minute=30, timezone=IST),
        id="fii_dii_1830_collection",
        max_instances=1,
    )
    scheduler.add_job(
        _job_instrument_sync,
        trigger=IntervalTrigger(minutes=5),
        id="instrument_master_daily_sync",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        _job_news_poll,
        trigger=IntervalTrigger(minutes=7),
        id="market_news_poll",
        max_instances=1,
        coalesce=True,
    )

    def _job_stream_sync():
        now = datetime.now(IST)
        if is_nse_market_hours(now):
            try:
                open_syms = [t["symbol"] for t in orchestrator.ledger.get_open_trades()]
                stream_syms = list(dict.fromkeys([*CORE_BENCHMARK_SYMBOLS, *open_syms]))
                failover.start_live_stream(stream_syms)
            except Exception:
                logger.exception("WebSocket live stream sync failed.")
        else:
            failover.stop_live_stream()

    _job_stream_sync()
    scheduler.add_job(
        _job_stream_sync,
        trigger=IntervalTrigger(minutes=2),
        id="websocket_stream_sync",
        max_instances=1,
        coalesce=True,
    )

    def _graceful_shutdown(signum, _frame):
        logger.info("Worker received signal %s; shutting down WebSocket streams and scheduler.", signum)
        try:
            failover.stop_live_stream()
        except Exception:
            pass
        try:
            ledger.record_worker_heartbeat("stockyari-worker", "STOPPED", {"signal": signum})
        except Exception:
            pass
        try:
            scheduler.shutdown(wait=False)
        except Exception:
            pass

    for sig_name in ("SIGTERM", "SIGINT"):
        sig_obj = getattr(signal, sig_name, None)
        if sig_obj is not None:
            signal.signal(sig_obj, _graceful_shutdown)

    logger.info("StockYari %s worker started (%s).", APP_VERSION, RISK_POLICY.EXECUTION_MODE)
    ledger.record_worker_heartbeat("stockyari-worker", "STARTED", {"mode": RISK_POLICY.EXECUTION_MODE})
    try:
        scheduler.start()
    finally:
        try:
            failover.stop_live_stream()
        finally:
            ledger.release_worker_lease("stockyari-worker", worker_id)


if __name__ == "__main__":
    run_worker_forever()
