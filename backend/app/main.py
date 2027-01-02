import asyncio
import json
import os
import threading as _threading
import time as _time
from collections import defaultdict as _defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse as _JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from app.data.nse_calendar import is_nse_trading_day
from app.security import is_authorized_api_key, is_production_env

from app.alerts.telegram import TelegramNotifier
from app.autonomy.independent_agents import AGENT_PROFILES, IndependentAgentManager
from app.autonomy.orchestrator import AutonomousOrchestrator
from app.autonomy.supervisor import CentralSupervisor
from app.config import APP_VERSION, NEWS_MAX_AGE_HOURS, RISK_POLICY
from app.data.broker_diagnostics import run_broker_diagnostics
from app.data.failover_manager import DEFAULT_UNIVERSE, SECTOR_INDICES, MarketDataFailoverManager
from app.models.schemas import AssetType, DataStatus, MarketDataRecord, MarketRegime, OptionLeg, Side, TradeProposal
from app.portfolio.ledger_store import PersistentLedgerStore
from app.replay.engine import MarketReplayManager
from app.intelligence.fii_dii_collector import FiiDiiCollector
from app.intelligence.market_intelligence import MarketIntelligenceEngine
from app.intelligence.news_service import MarketNewsService
from app.strategies.indicators import atr, ema, market_features, rsi, vwap
from app.data.instrument_master import InstrumentMasterService
from app.autonomy.specialist_agents import AgentInput, StockYariAIOrchestrator
from app.strategies.strategy_suite import run_strategy_suite
from app.backtest.engine import BacktestEngine
from app.strategies.options import analyze_option_chain, black_scholes_greeks
from app.strategies.options_payoff import calculate_defined_risk_payoff
from app.strategies.options_engine import run_options_safety_suite
from app.strategies.stock_scanner import StockScannerAgent, scanner_row
from app.worker import SCANNER_STATE_KEY, _compute_nifty_change_pct, run_single_worker_tick

IST = ZoneInfo("Asia/Kolkata")
WORKER_STALLED_SECONDS = 300  # it reports every 30 seconds, or after a scan of about a minute
API_CANDLE_SECONDS = 6.0  # candles arrive about one per second and the app stops waiting after ten seconds

app = FastAPI(title="MY STOCK YAARI AI (STOCKYARI) V5", version=APP_VERSION)
_CORS_ORIGINS = [
    o.strip()
    for o in os.getenv(
        "STOCKYARI_CORS_ORIGINS",
        "http://localhost:5173,http://localhost:4173,http://localhost,https://localhost,capacitor://localhost",
    ).split(",")
    if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "OPTIONS"],
    allow_headers=["Content-Type", "X-Stockyari-API-Key"],
)

_RATE_LOCK = _threading.Lock()
_RATE_BUCKETS: Dict[str, List[float]] = _defaultdict(list)
_RATE_SENSITIVE_PREFIXES = (
    "/api/broker/kotak/login",
    "/api/broker/upstox/token",
    "/api/paper/execute",
    "/api/paper/square-off",
    "/api/settings",
)
_RATE_WINDOW_SEC = 60.0
_RATE_MAX_CALLS = int(os.getenv("STOCKYARI_RATE_LIMIT_PER_MIN", "60"))


@app.middleware("http")
async def _security_and_rate_limit_middleware(request, call_next):
    path = request.url.path
    if request.method in ("POST", "PUT", "DELETE") and any(path.startswith(p) for p in _RATE_SENSITIVE_PREFIXES):
        client_ip = request.client.host if request.client else "unknown"
        key = f"{client_ip}:{path}"
        now_t = _time.monotonic()
        with _RATE_LOCK:
            recent = [ts for ts in _RATE_BUCKETS[key] if (now_t - ts) <= _RATE_WINDOW_SEC]
            if len(recent) >= _RATE_MAX_CALLS:
                return _JSONResponse(
                    status_code=429,
                    content={"detail": "Rate limit exceeded for sensitive operation. Retry in 60s."},
                )
            recent.append(now_t)
            _RATE_BUCKETS[key] = recent

    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Execution-Mode", RISK_POLICY.EXECUTION_MODE)
    return response

_ledger = PersistentLedgerStore(os.getenv("SQLITE_PATH", "stockyari_v4_ledger.db"))
_notifier = TelegramNotifier(ledger=_ledger)
_orchestrator = AutonomousOrchestrator(_ledger, notifier=_notifier)
_orchestrator.recover_and_reconcile_on_restart()
_failover = MarketDataFailoverManager()
_failover.kotak.share_history_allowance(_ledger)
_failover.attach_session_store(_ledger)
_supervisor = CentralSupervisor()
_stock_scanner = StockScannerAgent()
_intelligence = MarketIntelligenceEngine()
_fii_collector = FiiDiiCollector()
_news_service = MarketNewsService()
_last_options_safety: Optional[Dict[str, Any]] = None
_instrument_master = InstrumentMasterService(
    _ledger.SessionLocal,
    kotak_provider=_failover.kotak,
    upstox_provider=_failover.upstox,
)
_failover.set_instrument_master(_instrument_master)
_multi_agent = StockYariAIOrchestrator()
_independent_agents = IndependentAgentManager(_orchestrator)
_backtest_engine = BacktestEngine()

# Hydrate latest FII/DII & News from persistent DB on startup
try:
    _latest_fii = _ledger.get_fii_dii_history(days=1)
    if _latest_fii:
        _r0 = _latest_fii[0]
        _intelligence.set_fii_dii_snapshot(
            fii_net_cr=_r0["fii_cash_net"],
            dii_net_cr=_r0["dii_cash_net"],
            trade_date=_r0["date"],
            source=_r0.get("raw_source") or "DB_HISTORY",
            timestamp=_r0.get("fetched_at"),
        )
    _recent_news = _ledger.get_market_news(limit=30)
    if _recent_news:
        _news_service._sync_to_intelligence(_recent_news, _intelligence)
except Exception:
    pass
_audit_logs: List[Dict[str, Any]] = []


def _seconds_since(timestamp: str) -> float:
    then = datetime.fromisoformat(timestamp)
    # Releases before V5 stored UTC without an offset.
    return (datetime.now(IST) - (then if then.tzinfo else then.replace(tzinfo=timezone.utc))).total_seconds()


def verify_api_key(x_stockyari_api_key: str = Header(default="")):
    if not is_authorized_api_key(x_stockyari_api_key):
        raise HTTPException(status_code=401, detail="Unauthorized: invalid or missing X-Stockyari-API-Key")
    return True


class ControlUpdate(BaseModel):
    master_autonomous_mode: bool | None = None
    intraday_enabled: bool | None = None
    options_enabled: bool | None = None
    swing_enabled: bool | None = None
    learning_enabled: bool | None = None
    emergency_pause: bool | None = None


class KotakLoginRequest(BaseModel):
    totp: str
    mobile_number: str = ""
    ucc: str = ""
    mpin: str = ""
    consumer_key: str = ""


class UpstoxTokenRequest(BaseModel):
    access_token: str


class PaperTradeRequest(BaseModel):
    proposal_id: Optional[str] = None
    symbol: str = Field(min_length=1, max_length=24)
    asset_type: AssetType = AssetType.EQUITY_INTRADAY
    side: Side = Side.BUY
    strategy_name: str = "MANUAL_PAPER"
    entry_price: Optional[float] = Field(default=None, gt=0)
    stop_loss: float = Field(gt=0)
    target_price: float = Field(gt=0)
    proposed_risk: float = Field(default=1000.0, gt=0, le=3000.0)
    reasoning: str = "Mobile PWA paper trade"


class CloseTradeRequest(BaseModel):
    exit_price: Optional[float] = None
    reason: Literal["MANUAL_EXIT"] = "MANUAL_EXIT"


class PartialCloseTradeRequest(BaseModel):
    exit_qty: int = Field(gt=0)
    exit_price: Optional[float] = None
    reason: str = "PARTIAL_EXIT"


class DemoAccountConfigRequest(BaseModel):
    starting_capital: Optional[float] = Field(default=None, ge=1000.0)
    agent_allocations: Optional[Dict[str, float]] = None


class DemoAccountResetRequest(BaseModel):
    confirm: bool = False
    starting_capital: Optional[float] = Field(default=None, ge=1000.0)
    reason: str = "User requested demo account reset"


class JournalRequest(BaseModel):
    order_id: Optional[str] = None
    symbol: str
    strategy_name: str = ""
    mistake_tag: str = "NONE"
    notes: str = ""
    net_pnl: float = 0.0


class SettingsRequest(BaseModel):
    settings: Dict[str, Any]


class FiiDiiRequest(BaseModel):
    fii_net_cr: float
    dii_net_cr: float
    trade_date: str
    source: str = "NSE_FII_DII_INGEST"


@app.get("/api/health/brokers", dependencies=[Depends(verify_api_key)])
def health_brokers():
    return run_broker_diagnostics(_failover, attempt_kotak_login=False)


@app.get("/api/health/system", dependencies=[Depends(verify_api_key)])
def health_system():
    now = datetime.now(IST)
    persistence = _ledger.check_read_write_persistence()
    heartbeat = _ledger.get_worker_heartbeat() if _ledger.check_health() else None
    worker_probe = _ledger.load_state("worker_broker_probe") if _ledger.check_health() else None
    broker_status = _failover.get_status()
    return {
        "status": "ok" if persistence.get("ok") else "degraded",
        "version": APP_VERSION,
        "timestamp_ist": now.isoformat(),
        "timezone": "Asia/Kolkata",
        "paper_only": RISK_POLICY.EXECUTION_MODE == "PAPER_ONLY",
        "execution_mode": RISK_POLICY.EXECUTION_MODE,
        "database": persistence,
        "worker_broker_probe": worker_probe,
        "scheduler": {
            "worker_heartbeat": heartbeat,
            "jobs": [
                "kotak_session_refresh (09:00, 13:00 IST Mon-Fri)",
                "market_scan_heartbeat (30s interval)",
                "market_news_poll (7m interval during market hours)",
                "eod_1500_squareoff (15:00 IST Mon-Fri)",
                "eod_1530_report (15:30 IST Mon-Fri)",
                "eod_1545_learning (15:45 IST Mon-Fri)",
                "fii_dii_1830_collection (18:30 IST Mon-Fri)",
            ],
        },
        "risk_limits": {
            "combined_daily_intraday_options_limit": RISK_POLICY.COMBINED_INTRADAY_OPTIONS_DAILY_RISK,
            "daily_warning_threshold": RISK_POLICY.DAILY_LOSS_WARNING_THRESHOLD,
            "swing_risk_limit": RISK_POLICY.SWING_MAX_RISK_PER_TRADE,
            "virtual_capital": RISK_POLICY.DEFAULT_VIRTUAL_CAPITAL,
            "intraday_entry_cutoff": RISK_POLICY.INTRADAY_ENTRY_CUTOFF.strftime("%H:%M"),
            "intraday_force_squareoff": RISK_POLICY.INTRADAY_FORCE_SQUAREOFF.strftime("%H:%M"),
        },
        "active_provider": broker_status["active_provider"],
        "data_status": broker_status["data_status"],
    }


@app.get("/api/health")
def health():
    broker_status = _failover.get_status()
    latest_error = next(
        (p["last_error"] for p in (broker_status["kotak_neo"], broker_status["upstox"]) if p["configured"] and p["last_error"]),
        None,
    )
    heartbeat = _ledger.get_worker_heartbeat() if _ledger.check_health() else None
    agents_snap = _ledger.load_state("agents_dashboard_snapshot") if _ledger.check_health() else None
    if not isinstance(agents_snap, dict):
        agents_snap = _orchestrator.build_agents_dashboard()
    if heartbeat and _seconds_since(heartbeat["last_heartbeat"]) > WORKER_STALLED_SECONDS:
        heartbeat = {**heartbeat, "status": "STALLED"}
    hb_details = (heartbeat or {}).get("last_cycle_summary") or {}
    return {
        "status": "ok",
        "version": APP_VERSION,
        "execution_mode": RISK_POLICY.EXECUTION_MODE,
        "paper_only": True,
        "db_healthy": _ledger.check_health(),
        "data_provider": broker_status["active_provider"],
        "data_mode": broker_status["data_status"],
        "combined_daily_risk_limit": RISK_POLICY.COMBINED_INTRADAY_OPTIONS_DAILY_RISK,
        "daily_warning_threshold": RISK_POLICY.DAILY_LOSS_WARNING_THRESHOLD,
        "swing_per_trade_risk_limit": RISK_POLICY.SWING_MAX_RISK_PER_TRADE,
        "worker_heartbeat": heartbeat,
        "last_market_data_update": hb_details.get("last_market_data_update"),
        "agent_health": {
            "total_agents": agents_snap.get("total_agents", 10),
            "online_agents": agents_snap.get("online_agents", 0),
            "degraded_agents": agents_snap.get("degraded_agents", 0),
            "current_regime": agents_snap.get("current_regime", "UNKNOWN"),
        },
        "latest_error": latest_error,
    }


def _control_status() -> Dict[str, Any]:
    _orchestrator.refresh_risk(datetime.now(IST))  # the worker, another process, opens and closes the trades
    return _orchestrator.get_control_center_status()


@app.get("/api/autonomy/status", dependencies=[Depends(verify_api_key)])
def autonomy_status():
    return _control_status()


@app.post("/api/autonomy/control", dependencies=[Depends(verify_api_key)])
def update_autonomy_control(payload: ControlUpdate):
    updates = payload.model_dump(exclude_none=True)
    _orchestrator.set_operator_controls(**updates)
    _ledger.append_audit_log("CONTROL_UPDATE", updates)
    _audit_logs.append({"ts": datetime.now(IST).isoformat(), "action": "CONTROL_UPDATE", "details": updates})
    return _control_status()


@app.post("/api/autonomy/pause", dependencies=[Depends(verify_api_key)])
def emergency_pause():
    _orchestrator.set_operator_controls(emergency_pause=True)
    _ledger.append_audit_log("EMERGENCY_PAUSE", {})
    _audit_logs.append({"ts": datetime.now(IST).isoformat(), "action": "EMERGENCY_PAUSE"})
    return _control_status()


@app.post("/api/autonomy/run-cycle", dependencies=[Depends(verify_api_key)])
def trigger_autonomy_cycle():
    return run_single_worker_tick(_orchestrator, _failover)


@app.get("/api/alerts/telegram/status", dependencies=[Depends(verify_api_key)])
def telegram_status():
    return _notifier.get_status()


@app.post("/api/alerts/telegram/test", dependencies=[Depends(verify_api_key)])
def telegram_test():
    res = _notifier.send_test_notification()
    _ledger.append_audit_log("TELEGRAM_TEST", {"ok": res.get("ok"), "configured": res.get("configured")})
    return res


@app.get("/api/alerts/telegram/logs", dependencies=[Depends(verify_api_key)])
def telegram_logs():
    return {"logs": _ledger.get_telegram_delivery_logs(100)}


# --- Broker & Failover Routes ---
@app.post("/api/broker/kotak/login", dependencies=[Depends(verify_api_key)])
def kotak_login(req: KotakLoginRequest):
    res = _failover.kotak.login_totp(
        totp=req.totp,
        mobile_number=req.mobile_number,
        ucc=req.ucc,
        mpin=req.mpin,
        consumer_key=req.consumer_key,
    )
    _ledger.append_audit_log("KOTAK_TOTP_LOGIN", {"ok": res.get("ok"), "error": res.get("error")})
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Kotak Neo login failed"))
    _failover.active_provider = _failover.kotak.provider_name()
    _failover.active_data_status = "UNAVAILABLE"
    _failover.persist_kotak_session()
    return res


@app.post("/api/broker/upstox/token", dependencies=[Depends(verify_api_key)])
def set_upstox_token(req: UpstoxTokenRequest):
    if not req.access_token.strip():
        raise HTTPException(status_code=400, detail="Upstox access_token cannot be empty")
    _failover.upstox.set_access_token(req.access_token)
    _failover.persist_upstox_session()
    _ledger.append_audit_log("UPSTOX_TOKEN_UPDATED", {"configured": True})
    return {"ok": True, "provider": _failover.upstox.provider_name(), "healthy": _failover.upstox.is_healthy()}


@app.get("/api/broker/status", dependencies=[Depends(verify_api_key)])
def broker_status():
    _failover.sync_shared_sessions()
    return _failover.get_status()


# --- Market Data, Charts, Options & Scanner ---
def _quote_for_app(q: MarketDataRecord) -> Dict[str, Any]:
    return {
        "symbol": q.symbol,
        "ltp": q.ltp,
        "source": q.source,
        "provider": q.source,
        "status": "DEMO_SAMPLE" if q.status == DataStatus.SAMPLE else q.status.value,
        "bid": q.bid,
        "ask": q.ask,
        "volume": q.volume,
        "change_pct": round(q.change_pct, 2) if q.change_pct is not None else None,
        "high_52w": q.high_52w,
        "low_52w": q.low_52w,
        "exchange_timestamp": q.exchange_timestamp.isoformat(),
        "received_timestamp": q.received_timestamp.isoformat(),
        "delay_seconds": round(q.delay_seconds, 2),
    }


@app.get("/api/market/quotes", dependencies=[Depends(verify_api_key)])
def market_quotes(symbols: Optional[str] = None):
    sym_list = [s.strip().upper() for s in symbols.split(",") if s.strip()] if symbols else DEFAULT_UNIVERSE
    quotes = _failover.get_quotes(sym_list, allow_demo_preview=False)
    return {
        "data_status": _failover.active_data_status,
        "provider": _failover.active_provider,
        "quotes": {sym: _quote_for_app(q) for sym, q in quotes.items()},
    }


@app.get("/api/market/history/{symbol}", dependencies=[Depends(verify_api_key)])
def market_history(symbol: str, interval: str = "15m", days: int = 10):
    data = _failover.get_historical_candles(symbol.upper(), interval=interval, days=days)
    candles = data.get("candles", [])
    closes = [c["close"] for c in candles]
    highs = [c["high"] for c in candles]
    lows = [c["low"] for c in candles]
    return {
        **data,
        "indicators": {
            "ema_9": round(ema(closes, 9), 2) if closes else 0.0,
            "ema_21": round(ema(closes, 21), 2) if closes else 0.0,
            "rsi_14": round(rsi(closes, 14), 2) if len(closes) >= 15 else 50.0,
            "atr_14": round(atr(highs, lows, closes, 14), 2) if len(closes) >= 15 else 0.0,
            "vwap": round(vwap(closes[-20:], [int(c.get("volume", 0)) for c in candles[-20:]]), 2) if closes else 0.0,
        },
    }


@app.get("/api/market/calendar", dependencies=[Depends(verify_api_key)])
def market_calendar():
    from app.data.nse_calendar import get_market_session_status
    return get_market_session_status(datetime.now(IST))


@app.get("/api/market/expiries/{symbol}", dependencies=[Depends(verify_api_key)])
def market_expiries(symbol: str = "NIFTY"):
    return _failover.get_expiries(symbol.upper())


@app.get("/api/market/option-chain/{symbol}", dependencies=[Depends(verify_api_key)])
def option_chain(symbol: str = "NIFTY", expiry: Optional[str] = None):
    sym = symbol.upper()
    raw = _failover.get_option_chain(sym, expiry=expiry)
    chain = raw.get("chain", [])
    analytics = analyze_option_chain(chain) if chain else {"pcr_oi": None}
    spot = raw.get("spot") or (chain[len(chain) // 2]["strike"] if chain else 0.0)
    atm = min(chain, key=lambda r: abs(r["strike"] - spot)) if (chain and spot > 0) else None
    atm_iv = (float(atm.get("ce_iv") or 14.0) / 100.0) if atm else 0.14
    greeks = black_scholes_greeks(spot, atm["strike"], 7 / 365.0, 0.07, max(0.05, atm_iv), "CE") if atm else {}
    raw_lot = (atm.get("lot_size") if atm else None) or raw.get("lot_size")
    lot_sz = int(raw_lot) if raw_lot and int(raw_lot) > 0 else None
    payoff = None
    if atm and lot_sz and len(chain) >= 2:
        atm_idx = chain.index(atm)
        otm = chain[atm_idx + 1] if atm_idx + 1 < len(chain) else None
        atm_prem = float(atm.get("ce_ltp") or 0.0)
        otm_prem = float(otm.get("ce_ltp") or 0.0) if otm else 0.0
        if atm_prem > 0 and otm is not None and otm_prem >= 0:
            payoff = calculate_defined_risk_payoff([
                OptionLeg(symbol=sym, strike=atm["strike"], option_type="CE", side=Side.BUY, premium=atm_prem, lots=1, lot_size=lot_sz),
                OptionLeg(symbol=sym, strike=otm["strike"], option_type="CE", side=Side.SELL, premium=otm_prem, lots=1, lot_size=lot_sz),
            ])
    expiries = sorted({str(r.get("expiry")) for r in chain if r.get("expiry")})
    if raw.get("expiry") and raw.get("expiry") not in expiries:
        expiries.insert(0, str(raw.get("expiry")))
    payoff_curve = []
    if atm and lot_sz and len(chain) >= 2:
        atm_idx = chain.index(atm)
        otm = chain[atm_idx + 1] if atm_idx + 1 < len(chain) else None
        atm_prem = float(atm.get("ce_ltp") or 0.0)
        otm_prem = float(otm.get("ce_ltp") or 0.0) if otm else 0.0
        if atm_prem > 0 and otm is not None and otm_prem >= 0:
            low_s = min(float(atm["strike"]), float(otm["strike"])) - 300
            high_s = max(float(atm["strike"]), float(otm["strike"])) + 300
            step = max(50.0, (high_s - low_s) / 12.0)
            px = low_s
            while px <= high_s + 1e-6:
                long_val = max(0.0, px - float(atm["strike"])) - atm_prem
                short_val = otm_prem - max(0.0, px - float(otm["strike"]))
                payoff_curve.append({"spot": round(px, 0), "pnl": round((long_val + short_val) * lot_sz, 2)})
                px += step
    return {
        **raw,
        "spot": spot,
        "expiries": expiries,
        "lot_size": lot_sz,
        "is_demo_sample": raw.get("data_status") == "DEMO_SAMPLE",
        "analytics": analytics,
        "atm_ce_greeks": greeks,
        "sample_spread_payoff": payoff,
        "payoff_curve": payoff_curve,
    }


@app.get("/api/scanner/run", dependencies=[Depends(verify_api_key)])
def run_scanner(
    exchange: Optional[str] = None,
    sector: Optional[str] = None,
    fo_only: bool = False,
    limit: int = 100,
    offset: int = 0,
):
    now = datetime.now(IST)
    unfiltered = not (exchange or sector or fo_only or offset)
    snapshot = _ledger.load_state(SCANNER_STATE_KEY) if unfiltered else None
    if snapshot and (now - datetime.fromisoformat(snapshot["generated_at"])).total_seconds() < 180:
        # The app polls every 15 seconds. The worker has already spent the candle requests on this scan.
        rows, alerts = snapshot["setups"][:limit], snapshot["alerts"]
    else:
        universe = _failover.get_active_universe(
            exchange=exchange, sector=sector, has_fno_only=fo_only, limit=limit, offset=offset
        )
        quotes = _failover.get_quotes(universe)
        live = {
            sym: q for sym, q in quotes.items()
            if sym not in ("NIFTY", "BANKNIFTY", "INDIAVIX") and q.status in (DataStatus.LIVE, DataStatus.DELAYED)
        }
        movers = sorted(live, key=lambda sym: abs(live[sym].change_pct or 0.0), reverse=True)
        found = _failover.get_candles_within(movers, API_CANDLE_SECONDS)
        candles = {sym: hist for sym, hist in found.items() if hist.get("data_status") in ("LIVE", "DELAYED")}
        rows = []
        for sym, hist in candles.items():
            micro = _intelligence.analyze_symbol_microstructure(
                sym, live[sym], hist.get("candles", []), data_status=hist["data_status"], now_ist=now
            )
            row = scanner_row(live[sym], hist.get("candles", []), micro)
            if row:
                rows.append(row)
        alerts = _stock_scanner.scan_universe({sym: live[sym] for sym in candles}, candles, now_ist=now)
        for alert in alerts:
            if alert.get("quality_score", 0) >= 80:
                _notifier.send_opportunity_alert(alert)
    _supervisor.record_cycle_success("stock_scanner", signals_count=len(alerts))
    return {
        "data_status": _failover.active_data_status,
        "provider": _failover.active_provider,
        "setups": rows,
        "alerts": alerts,
    }


# --- Paper Trading Execution & Portfolio ---
@app.post("/api/paper/execute", dependencies=[Depends(verify_api_key)])
def execute_paper_trade(req: PaperTradeRequest):
    # Manual paper entries must honor the durable emergency stop after API restarts.
    emergency_state = _ledger.load_state("emergency_stop_state")
    if isinstance(emergency_state, dict) and emergency_state.get("active"):
        reason = str(emergency_state.get("reason") or "Emergency stop active")
        _orchestrator.risk.trigger_emergency_stop(reason)
        raise HTTPException(status_code=423, detail=f"Emergency stop active: {reason}")
    if _orchestrator.risk.emergency_stop_active:
        raise HTTPException(
            status_code=423,
            detail=f"Emergency stop active: {_orchestrator.risk.emergency_stop_reason or 'User triggered'}",
        )
    now = datetime.now(IST)
    sym = req.symbol.upper()
    quote = _failover.get_quote(sym, allow_demo_preview=False)
    if quote.status not in (DataStatus.LIVE, DataStatus.DELAYED):
        raise HTTPException(400, f"{quote.status.value}: fresh market quote required; SAMPLE and cached prices cannot execute.")
    # The price on the user's screen may be minutes old. It must be close to the market, but the market fills the order.
    entry_px = quote.ltp
    if req.entry_price and abs(req.entry_price - entry_px) / entry_px > RISK_POLICY.MAX_ENTRY_PRICE_DEVIATION_PCT:
        raise HTTPException(400, f"Price has moved to ₹{entry_px:.2f} since ₹{req.entry_price:.2f} was shown. Refresh and try again.")

    hist = _failover.get_historical_candles(sym, interval="15m", days=10)
    sym_intel = _intelligence.analyze_symbol_microstructure(
        sym, quote, hist.get("candles") or [], data_status=hist.get("data_status", quote.status.value), now_ist=now
    )
    vix_q = _failover.get_quote("INDIAVIX", allow_demo_preview=False)
    vix_intel = _intelligence.analyze_india_vix(vix_q, now)
    fii_intel = _intelligence.analyze_fii_dii(now)
    risk_unit = max(0.01, abs(entry_px - req.stop_loss))
    target_2 = round(entry_px + 3.0 * risk_unit if req.side == "BUY" else entry_px - 3.0 * risk_unit, 2)

    prop = TradeProposal(
        proposal_id=req.proposal_id or f"PWA-{sym}-{now.strftime('%Y%m%d%H%M%S%f')}",
        symbol=sym,
        asset_type=AssetType(req.asset_type),
        side=Side(req.side),
        strategy_name=req.strategy_name,
        entry_price=entry_px,
        stop_loss=req.stop_loss,
        target_price=req.target_price,
        target_2=target_2,
        proposed_risk=req.proposed_risk,
        market_regime=MarketRegime.STRONG_BULLISH if req.side == "BUY" else MarketRegime.STRONG_BEARISH,
        reasoning=req.reasoning,
        trade_context={
            "indicators": sym_intel.get("indicators") or {},
            "intelligence": {
                "symbol_microstructure": sym_intel,
                "india_vix": vix_intel,
                "fii_dii": fii_intel,
            },
        },
    )
    now = datetime.now(IST)
    is_trading_day, _ = is_nse_trading_day(now)
    if is_trading_day and _orchestrator.risk.check_session_window(now):
        raise HTTPException(400, "Outside regular market session.")
    res = _orchestrator.execute_validated_proposal(prop, quote, now, is_holiday=not is_trading_day, manual=True)
    if not res.get("approved"):
        raise HTTPException(status_code=400, detail=res.get("reason", "Rejected by DeterministicRiskEngine"))
    return res


@app.post("/api/paper/close/{order_id}", dependencies=[Depends(verify_api_key)])
def close_paper_trade(order_id: str, req: CloseTradeRequest):
    trade = _ledger.get_trade(order_id)
    if not trade:
        raise HTTPException(status_code=404, detail="Trade not found")
    q = _failover.get_quote(trade["symbol"], allow_demo_preview=False)
    now = datetime.now(IST)
    if not q.executable_at(trade["symbol"], now, RISK_POLICY.MAX_DATA_STALENESS_SECONDS):
        raise HTTPException(400, "Fresh LIVE or DELAYED market quote required for exit.")
    if req.exit_price is not None and req.exit_price != q.ltp:
        raise HTTPException(400, "Exit price must match the current quote.")
    closed = _orchestrator.close_trade_by_id(order_id, q.ltp, reason=req.reason, now_ist=now)
    if not closed:
        raise HTTPException(status_code=400, detail="Trade is already closed")
    return {"trade": closed}


@app.post("/api/paper/partial-close/{order_id}", dependencies=[Depends(verify_api_key)])
def partial_close_paper_trade(order_id: str, req: PartialCloseTradeRequest):
    trade = _ledger.get_trade(order_id)
    if not trade:
        raise HTTPException(status_code=404, detail="Trade not found")
    q = _failover.get_quote(trade["symbol"], allow_demo_preview=False)
    now = datetime.now(IST)
    if not q.executable_at(trade["symbol"], now, RISK_POLICY.MAX_DATA_STALENESS_SECONDS):
        raise HTTPException(400, "Fresh LIVE or DELAYED market quote required for partial exit.")
    if req.exit_price is not None and req.exit_price != q.ltp:
        raise HTTPException(400, "Exit price must match the current quote.")
    updated = _orchestrator.partial_close_trade_by_id(
        order_id, req.exit_qty, q.ltp, reason=req.reason, now_ist=now
    )
    if not updated:
        raise HTTPException(status_code=400, detail="Partial exit failed or trade already closed.")
    return {"trade": updated, "demo_account": _orchestrator.demo_account.reconcile()}


@app.get("/api/demo-account", dependencies=[Depends(verify_api_key)])
def get_demo_account():
    open_syms = [t["symbol"] for t in _ledger.get_open_trades()] if _ledger.check_health() else []
    quotes = _failover.get_quotes(list(dict.fromkeys([*DEFAULT_UNIVERSE, *open_syms])), allow_demo_preview=False)
    return _orchestrator.demo_account.reconcile(quotes=quotes)


@app.put("/api/demo-account/config", dependencies=[Depends(verify_api_key)])
def update_demo_account_config(req: DemoAccountConfigRequest):
    try:
        cfg = _orchestrator.demo_account.update_config(
            starting_capital=req.starting_capital,
            agent_allocations=req.agent_allocations,
        )
        return {"ok": True, "config": cfg, "demo_account": _orchestrator.demo_account.reconcile()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/demo-account/reset", dependencies=[Depends(verify_api_key)])
def reset_demo_account(req: DemoAccountResetRequest):
    try:
        snap = _orchestrator.demo_account.reset_account(
            confirm=req.confirm,
            starting_capital=req.starting_capital,
            reason=req.reason,
        )
        _orchestrator.refresh_risk(datetime.now(IST))
        return {"ok": True, "demo_account": snap}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/paper/square-off", dependencies=[Depends(verify_api_key)])
def emergency_square_off():
    open_syms = [t["symbol"] for t in _ledger.get_open_trades()]
    syms = list(dict.fromkeys([*DEFAULT_UNIVERSE, *open_syms]))
    quotes = _failover.get_quotes(syms, allow_demo_preview=False)
    closed_ids = _orchestrator.force_square_off_intraday(quotes)
    return {"squared_off_order_ids": closed_ids, "count": len(closed_ids)}


@app.get("/api/trades", dependencies=[Depends(verify_api_key)])
def list_trades():
    return {"trades": _ledger.get_all_trades()}


@app.get("/api/portfolio/summary", dependencies=[Depends(verify_api_key)])
def portfolio_summary():
    _orchestrator.refresh_risk(datetime.now(IST))
    open_syms = [t["symbol"] for t in _ledger.get_open_trades()] if _ledger.check_health() else []
    syms = list(dict.fromkeys([*DEFAULT_UNIVERSE, *open_syms]))
    quotes = _failover.get_quotes(syms, allow_demo_preview=False)
    return _orchestrator.get_portfolio_summary(quotes)


@app.get("/api/portfolio/analytics", dependencies=[Depends(verify_api_key)])
def portfolio_analytics():
    _orchestrator.refresh_risk(datetime.now(IST))
    open_syms = [t["symbol"] for t in _ledger.get_open_trades()] if _ledger.check_health() else []
    syms = list(dict.fromkeys([*DEFAULT_UNIVERSE, *open_syms]))
    quotes = _failover.get_quotes(syms, allow_demo_preview=False)
    return _orchestrator.get_portfolio_analytics(quotes, now_ist=datetime.now(IST))


@app.get("/api/trades/{order_id}/detail", dependencies=[Depends(verify_api_key)])
def trade_detail(order_id: str):
    trade = _ledger.get_trade(order_id)
    if not trade:
        raise HTTPException(status_code=404, detail="Trade not found")
    q = _failover.get_quote(trade["symbol"], allow_demo_preview=False) if trade["status"] == "OPEN" else None
    detail = _orchestrator.get_trade_detail(order_id, current_quote=q)
    if not detail:
        raise HTTPException(status_code=404, detail="Trade not found")
    return detail


@app.get("/api/intelligence/overview", dependencies=[Depends(verify_api_key)])
def intelligence_overview():
    now = datetime.now(IST)
    all_syms = list(dict.fromkeys([*DEFAULT_UNIVERSE, *SECTOR_INDICES]))
    quotes = _failover.get_quotes(all_syms, allow_demo_preview=False)
    # Indices whose name the broker does not know would only waste candle requests.
    known = [sym for sym in all_syms if sym != "INDIAVIX" and quotes[sym].status != DataStatus.INVALID]
    candles_map = _failover.get_candles_within(known, API_CANDLE_SECONDS)
    nifty_chg = _compute_nifty_change_pct(quotes, _failover) or 0.0
    oc_raw = _failover.get_option_chain("NIFTY")
    return _intelligence.build_overview(quotes, candles_map, nifty_chg, option_chain_raw=oc_raw, now_ist=now)


@app.get("/api/intelligence/symbol/{symbol}", dependencies=[Depends(verify_api_key)])
def intelligence_symbol(symbol: str):
    sym = symbol.upper()
    q = _failover.get_quote(sym, allow_demo_preview=False)
    hist = _failover.get_historical_candles(sym, interval="15m", days=10)
    return _intelligence.analyze_symbol_microstructure(
        sym, q, hist.get("candles") or [], data_status=hist.get("data_status", q.status.value), now_ist=datetime.now(IST)
    )


@app.post("/api/intelligence/fii-dii", dependencies=[Depends(verify_api_key)])
def ingest_fii_dii(req: FiiDiiRequest):
    if not _ledger.check_health():
        raise HTTPException(status_code=503, detail="Database unavailable; FII/DII record could not be persisted.")
    persisted = _ledger.upsert_fii_dii_history(
        trade_date=req.trade_date,
        fii_cash_net=req.fii_net_cr,
        dii_cash_net=req.dii_net_cr,
        raw_source=req.source,
    )
    if not persisted:
        raise HTTPException(status_code=503, detail="Failed to persist FII/DII record.")
    return _intelligence.set_fii_dii_snapshot(
        fii_net_cr=req.fii_net_cr,
        dii_net_cr=req.dii_net_cr,
        trade_date=req.trade_date,
        source=req.source,
    )


@app.get("/api/market/fii-dii", dependencies=[Depends(verify_api_key)])
def get_market_fii_dii(days: int = 30):
    history = _ledger.get_fii_dii_history(days=days)
    latest = history[0] if history else None
    last_7 = history[:7]
    last_30 = history[:30]
    return {
        "status": "LIVE" if history else "UNAVAILABLE",
        "days_requested": days,
        "count": len(history),
        "latest": latest,
        "summary_7d": {
            "fii_cash_net": round(sum(r["fii_cash_net"] for r in last_7), 2),
            "dii_cash_net": round(sum(r["dii_cash_net"] for r in last_7), 2),
            "total_net": round(sum(r["total_net"] for r in last_7), 2),
        },
        "summary_30d": {
            "fii_cash_net": round(sum(r["fii_cash_net"] for r in last_30), 2),
            "dii_cash_net": round(sum(r["dii_cash_net"] for r in last_30), 2),
            "total_net": round(sum(r["total_net"] for r in last_30), 2),
        },
        "history": history,
    }


@app.post("/api/market/fii-dii/collect", dependencies=[Depends(verify_api_key)])
def trigger_fii_dii_collect():
    res = _fii_collector.collect_and_store(_ledger, intelligence=_intelligence)
    _ledger.append_audit_log("FII_DII_MANUAL_COLLECT", {"ok": res.get("ok"), "status": res.get("status")})
    return res


@app.get("/api/market/news", dependencies=[Depends(verify_api_key)])
def get_market_news(symbol: Optional[str] = None, limit: int = 50):
    items = _ledger.get_market_news(symbol=symbol, limit=limit)
    return {
        "status": "LIVE" if items else "UNAVAILABLE",
        "count": len(items),
        "symbol": symbol.upper() if symbol else None,
        "items": items,
        "last_polled_at": _news_service.last_polled_at,
    }


@app.post("/api/market/news/refresh", dependencies=[Depends(verify_api_key)])
async def refresh_market_news():
    res = await _news_service.poll_announcements_async(_ledger, intelligence=_intelligence)
    _ledger.append_audit_log("MARKET_NEWS_REFRESH", {"ok": res.get("ok"), "inserted": res.get("inserted", 0)})
    return res


@app.get("/api/journal", dependencies=[Depends(verify_api_key)])
def list_journal():
    return {"entries": _ledger.get_journal_entries()}


@app.post("/api/journal", dependencies=[Depends(verify_api_key)])
def create_journal_entry(req: JournalRequest):
    entry = _ledger.add_journal_entry(req.model_dump())
    return {"entry": entry}


@app.get("/api/ai/brain", dependencies=[Depends(verify_api_key)])
def ai_brain():
    base_dir = Path(__file__).resolve().parents[1]
    lessons_path = base_dir / "memory" / "lessons_learned.json"
    weights_path = base_dir / "memory" / "strategy_weights.json"
    lessons = json.loads(lessons_path.read_text(encoding="utf-8")) if lessons_path.exists() else {"lessons": []}
    weights = json.loads(weights_path.read_text(encoding="utf-8")) if weights_path.exists() else {}
    summary = _orchestrator.get_portfolio_summary()
    return {
        "win_rate": summary["win_rate"],
        "profit_factor": summary["profit_factor"],
        "closed_count": summary["closed_count"],
        "lessons": lessons.get("lessons", []),
        "strategy_weights": weights,
    }


@app.get("/api/logs", dependencies=[Depends(verify_api_key)])
def list_logs():
    db_logs = _ledger.get_audit_logs(100)
    combined = db_logs if db_logs else _audit_logs[-50:]
    return {"logs": combined}


ALLOWED_SETTINGS_SCHEMA: Dict[str, Any] = {
    "ui_theme": (str, {"dark", "light"}),
    "default_exchange": (str, {"NSE", "BSE"}),
    "default_timeframe": (str, {"1m", "5m", "15m", "30m", "1h", "1d"}),
    "chart_type": (str, {"candlestick", "line", "area"}),
    "watchlist": (list, None),
    "auto_refresh_seconds": (int, (5, 300)),
    "notifications_enabled": (bool, None),
    "compact_mode": (bool, None),
    "default_asset_view": (str, {"ALL", "INTRADAY", "SWING", "OPTIONS"}),
}


def _validate_setting_entry(key: str, val: Any) -> Any:
    if key.startswith("__") or key not in ALLOWED_SETTINGS_SCHEMA:
        raise HTTPException(status_code=400, detail=f"Setting key {key!r} is not in the permitted allowlist.")
    expected_type, constraint = ALLOWED_SETTINGS_SCHEMA[key]
    if expected_type is int and isinstance(val, bool):
        raise HTTPException(status_code=400, detail=f"Setting {key!r} must be an integer.")
    if not isinstance(val, expected_type):
        raise HTTPException(status_code=400, detail=f"Setting {key!r} has invalid type.")
    if expected_type is str:
        norm = val.strip()
        if constraint and norm not in constraint:
            raise HTTPException(status_code=400, detail=f"Setting {key!r} must be one of {sorted(constraint)}.")
        return norm
    if expected_type is int and isinstance(constraint, tuple):
        lo, hi = constraint
        if val < lo or val > hi:
            raise HTTPException(status_code=400, detail=f"Setting {key!r} must be between {lo} and {hi}.")
        return val
    if key == "watchlist":
        cleaned = [str(s).strip().upper() for s in val if isinstance(s, str) and s.strip()][:50]
        return list(dict.fromkeys(cleaned))
    return val


@app.get("/api/settings", dependencies=[Depends(verify_api_key)])
def get_settings():
    all_settings = _ledger.get_settings()
    visible = {k: v for k, v in all_settings.items() if not str(k).startswith("__")}
    return {"settings": visible, "allowed_keys": sorted(ALLOWED_SETTINGS_SCHEMA.keys())}


@app.post("/api/settings", dependencies=[Depends(verify_api_key)])
def update_settings(req: SettingsRequest):
    if len(req.settings) > 20:
        raise HTTPException(status_code=400, detail="Too many settings keys in single request.")
    validated = {k: _validate_setting_entry(k, v) for k, v in req.settings.items()}
    for k, v in validated.items():
        _ledger.save_setting(k, v)
    _ledger.append_audit_log("SETTINGS_UPDATED", {"keys": sorted(validated.keys())})
    return get_settings()



class SpreadPaperRequest(BaseModel):
    symbol: str = Field(default="NIFTY", min_length=1, max_length=24)
    strategy_name: str = "OPTIONS_BULL_CALL_SPREAD"
    long_strike: float = Field(gt=0)
    short_strike: float = Field(gt=0)
    long_premium: float = Field(gt=0)
    short_premium: float = Field(ge=0)
    lots: int = Field(default=1, gt=0)
    lot_size: Optional[int] = Field(default=None, gt=0)
    option_type: str = "CE"


@app.post("/api/paper/execute-spread", dependencies=[Depends(verify_api_key)])
def execute_spread_trade(req: SpreadPaperRequest):
    now = datetime.now(IST)
    sym = req.symbol.upper()
    quote = _failover.get_quote(sym, allow_demo_preview=False)
    if quote.status not in (DataStatus.LIVE, DataStatus.DELAYED) or quote.ltp <= 0:
        raise HTTPException(status_code=400, detail="A fresh LIVE/DELAYED underlying quote is required; paper spread blocked.")

    oc = _failover.get_option_chain(sym)
    if oc.get("data_status") not in ("LIVE", "DELAYED"):
        raise HTTPException(status_code=400, detail="A LIVE/DELAYED option chain is required; CACHED/DEMO_SAMPLE data cannot open a paper spread.")
    chain = oc.get("chain") or []
    opt_type = req.option_type.upper()
    if opt_type not in ("CE", "PE") or req.long_strike == req.short_strike:
        raise HTTPException(status_code=400, detail="Invalid option type or spread strikes.")

    long_row = next((r for r in chain if abs(float(r.get("strike") or 0.0) - req.long_strike) < 0.001), None)
    short_row = next((r for r in chain if abs(float(r.get("strike") or 0.0) - req.short_strike) < 0.001), None)
    premium_key = "ce_ltp" if opt_type == "CE" else "pe_ltp"
    if long_row is None or short_row is None:
        raise HTTPException(status_code=400, detail="Requested strikes are not present in the verified live option chain.")
    long_premium = float(long_row.get(premium_key) or 0.0)
    short_premium = float(short_row.get(premium_key) or 0.0)
    if long_premium <= 0 or short_premium <= 0:
        raise HTTPException(status_code=400, detail="Live option premiums are missing or invalid; paper spread blocked.")

    chain_lot = oc.get("lot_size") or long_row.get("lot_size") or short_row.get("lot_size")
    lot_sz = int(chain_lot) if chain_lot and int(chain_lot) > 0 else None
    if not lot_sz:
        raise HTTPException(status_code=400, detail=f"Verified live lot_size unavailable for {sym}; cannot execute spread.")
    if req.lot_size is not None and req.lot_size != lot_sz:
        raise HTTPException(status_code=400, detail="Client lot_size does not match the verified live option chain.")

    legs = [
        OptionLeg(symbol=sym, strike=req.long_strike, option_type=opt_type, side=Side.BUY, premium=long_premium, lots=req.lots, lot_size=lot_sz),
        OptionLeg(symbol=sym, strike=req.short_strike, option_type=opt_type, side=Side.SELL, premium=short_premium, lots=req.lots, lot_size=lot_sz),
    ]
    payoff = calculate_defined_risk_payoff(legs)
    max_loss = max(1.0, float(payoff["max_loss"]))
    prop = TradeProposal(
        proposal_id=f"SPREAD-{sym}-{now.strftime('%Y%m%d%H%M%S%f')}",
        symbol=sym,
        asset_type=AssetType.OPTIONS,
        side=Side.BUY,
        strategy_name=req.strategy_name,
        entry_price=max(1.0, abs(long_premium - short_premium)),
        stop_loss=0.5,
        target_price=max(2.0, abs(req.short_strike - req.long_strike)),
        proposed_risk=max_loss,
        market_regime=MarketRegime.STRONG_BULLISH,
        reasoning=f"Defined-risk {opt_type} spread {req.long_strike}/{req.short_strike}",
        option_legs=legs,
        max_theoretical_loss=max_loss,
        lot_size=lot_sz,
    )
    now = datetime.now(IST)
    is_trading_day, _ = is_nse_trading_day(now)
    res = _orchestrator.execute_validated_proposal(prop, quote, now, is_holiday=not is_trading_day)
    if not res.get("approved"):
        raise HTTPException(status_code=400, detail=res.get("reason", "Rejected by DeterministicRiskEngine"))
    return {**res, "payoff": payoff}


@app.get("/api/supervisor/overview", dependencies=[Depends(verify_api_key)])
def supervisor_overview():
    quotes = _failover.get_quotes(DEFAULT_UNIVERSE, allow_demo_preview=False)
    summary = _orchestrator.get_portfolio_summary(quotes)
    return _supervisor.build_overview(
        all_trades=_ledger.get_all_trades(),
        quotes=quotes,
        portfolio_summary=summary,
        options_safety_report=_last_options_safety,
    )


@app.post("/api/options/safety-check", dependencies=[Depends(verify_api_key)])
def options_safety_check():
    global _last_options_safety
    report = run_options_safety_suite(datetime.now(IST))
    _last_options_safety = report
    # Options paper execution stays locked until leg-level persisted monitoring is enabled,
    # while recording deterministic verification status in the Central Supervisor.
    _supervisor.set_options_execution_lock(
        locked=not report["all_passed"],
        detail=f"{report['passed_count']}/{report['total_checks']} safety checks passed",
    )
    _ledger.append_audit_log("OPTIONS_SAFETY_SUITE", {
        "all_passed": report["all_passed"],
        "passed_count": report["passed_count"],
        "total_checks": report["total_checks"],
    })
    return report


@app.post("/api/alerts/telegram/daily-report", dependencies=[Depends(verify_api_key)])
def telegram_daily_report():
    now = datetime.now(IST)
    quotes = _failover.get_quotes(DEFAULT_UNIVERSE, allow_demo_preview=False)
    summary = _orchestrator.get_portfolio_summary(quotes)
    overview = _supervisor.build_overview(_ledger.get_all_trades(), quotes, summary, _last_options_safety)
    ok = _notifier.send_daily_performance_report(overview["portfolio"], overview["agents"], now.strftime("%Y-%m-%d"))
    return {"ok": ok, "trade_date": now.strftime("%Y-%m-%d"), "agents_reported": len(overview["agents"])}



def _format_instrument_for_ui(row: Dict[str, Any]) -> Dict[str, Any]:
    if row.get("has_fno"):  # a share's own lot is 1; its derivatives have another
        row = {**row, "lot_size": _instrument_master.get_lot_size(row["trading_symbol"], row["exchange"]) or row["lot_size"]}
    return {
        **row,
        "instrument_id": row.get("instrument_uid", ""),
        "symbol": row.get("trading_symbol", ""),
        "segment": row.get("instrument_type", ""),
        "is_fo_eligible": bool(row.get("has_fno", False)),
    }


@app.get("/api/instruments/search", dependencies=[Depends(verify_api_key)])
def search_instruments(
    q: str = "",
    exchange: Optional[str] = None,
    segment: Optional[str] = None,
    fo_only: bool = False,
    sector: Optional[str] = None,
    page: int = 1,
    limit: int = 50,
):
    if exchange and exchange.upper() in ("NFO", "BFO"):  # the app's names for the derivatives segments
        exchange, segment = ("NSE" if exchange.upper() == "NFO" else "BSE"), segment or "FO"
    res = _instrument_master.search(
        query=q,
        exchange=exchange,
        instrument_type=segment,
        sector=sector,
        has_fno=True if fo_only else None,
        active_only=True,
        page=page,
        page_size=limit,
    )
    items = [_format_instrument_for_ui(r) for r in res.get("items", [])]
    return {"count": res.get("total", len(items)), "page": res.get("page", 1), "pages": res["total_pages"], "instruments": items}


@app.get("/api/instruments/counts", dependencies=[Depends(verify_api_key)])
def instrument_counts():
    stats = _instrument_master.get_stats()
    by_type: Dict[str, int] = {}
    for types in stats["by_exchange_type"].values():
        for kind, count in types.items():
            by_type[kind] = by_type.get(kind, 0) + count
    return {
        "active_total": stats["total_active"],
        "inactive_total": stats["delisted_inactive"],
        "by_exchange_segment": {
            f"{ex}:{kind}": count for ex, types in stats["by_exchange_type"].items() for kind, count in types.items()
        },
        "by_exchange": {ex: sum(types.values()) for ex, types in stats["by_exchange_type"].items()},
        "by_type": by_type,
        "fno_eligible_equities": stats["fno_enabled_underlyings"],
        "last_sync": stats["last_sync"],
    }


@app.post("/api/instruments/sync", dependencies=[Depends(verify_api_key)])
def sync_instruments(prefer_provider: str = "KOTAK"):
    sync_res = _instrument_master.sync_all(prefer_provider=prefer_provider)
    return {"sync": sync_res, "counts": instrument_counts()}


@app.get("/api/instruments/fo-contracts/{underlying}", dependencies=[Depends(verify_api_key)])
def fo_contracts(underlying: str, exchange: Optional[str] = None, expiry: Optional[str] = None, segment: Optional[str] = None):
    sym = underlying.strip().upper()
    inst = _instrument_master.get_instrument(sym)
    eligible = bool(inst and inst.get("has_fno", False))
    contracts = _instrument_master.get_fno_contracts(sym, exchange=exchange, expiry=expiry, instrument_type=segment)
    return {
        "underlying": sym,
        "is_fo_eligible": eligible,
        "expiries": _instrument_master.get_expiries(sym, exchange=exchange),
        "count": len(contracts),
        "contracts": [_format_instrument_for_ui(c) for c in contracts],
    }


@app.get("/api/agents/dashboard", dependencies=[Depends(verify_api_key)])
def agents_dashboard():
    quotes = _failover.get_quotes(DEFAULT_UNIVERSE, allow_demo_preview=False)
    return _orchestrator.build_agents_dashboard(quotes=quotes)


@app.post("/api/agents/run-all-cycles", dependencies=[Depends(verify_api_key)])
def run_all_agent_cycles(allow_new_entries: bool = True):
    res = _independent_agents.run_all_independent_cycles(
        failover=_failover, allow_new_entries=allow_new_entries
    )
    quotes = _failover.get_quotes(DEFAULT_UNIVERSE, allow_demo_preview=False)
    dash = _orchestrator.build_agents_dashboard(quotes=quotes)
    _ledger.save_state("agents_dashboard_snapshot", dash)
    return {**res, "dashboard": dash}


@app.get("/api/agents/{agent_id}", dependencies=[Depends(verify_api_key)])
def get_single_agent(agent_id: str):
    if agent_id not in AGENT_PROFILES:
        raise HTTPException(status_code=404, detail=f"Unknown agent: {agent_id}")
    quotes = _failover.get_quotes(DEFAULT_UNIVERSE, allow_demo_preview=False)
    return _independent_agents.get_agent_detail(agent_id, quotes=quotes)


@app.post("/api/agents/{agent_id}/run-cycle", dependencies=[Depends(verify_api_key)])
def run_single_agent_cycle(agent_id: str, allow_new_entries: bool = True):
    if agent_id not in AGENT_PROFILES:
        raise HTTPException(status_code=404, detail=f"Unknown agent: {agent_id}")
    res = _independent_agents.run_agent_cycle(
        agent_id, failover=_failover, allow_new_entries=allow_new_entries
    )
    quotes = _failover.get_quotes(DEFAULT_UNIVERSE, allow_demo_preview=False)
    dash = _orchestrator.build_agents_dashboard(quotes=quotes)
    _ledger.save_state("agents_dashboard_snapshot", dash)
    return {**res, "agent": _independent_agents.get_agent_detail(agent_id, quotes=quotes)}


@app.get("/api/agents/evaluate/{symbol}", dependencies=[Depends(verify_api_key)])
def evaluate_multi_agent(symbol: str, timeframe: str = "15m"):
    sym = symbol.strip().upper()
    q = _failover.get_quote(sym, allow_demo_preview=False)
    hist = _failover.get_historical_candles(sym, interval=timeframe, days=15)
    candles = hist.get("candles") or []
    indicators = market_features(candles, q.ltp, hist.get("data_status"), timeframe) if (
        hist.get("interval", timeframe) == timeframe and q.executable_at(sym, datetime.now(IST), 15)
    ) else {}

    inst_meta = _instrument_master.get_instrument(sym)
    is_fo = bool(inst_meta and inst_meta.get('has_fno', False))
    oc = _failover.get_option_chain(sym) if is_fo else None
    fii_hist = _ledger.get_fii_dii_history(days=1)
    news_items = _ledger.get_market_news(symbol=sym, limit=10, max_age_hours=NEWS_MAX_AGE_HOURS)
    vix_q = _failover.get_quote("INDIAVIX", allow_demo_preview=False)
    macro = {
        "india_vix": vix_q.ltp if vix_q.status in (DataStatus.LIVE, DataStatus.DELAYED) and vix_q.ltp > 0 else None,
        "data_status": vix_q.status.value,
    }
    inp = AgentInput(
        symbol=sym,
        timeframe=timeframe,
        quote={
            "ltp": q.ltp,
            "bid": q.bid,
            "ask": q.ask,
            "bid_qty": q.bid_qty,
            "ask_qty": q.ask_qty,
            "source": q.source,
            "status": q.status.value,
        },
        candles=candles,
        indicators=indicators,
        option_chain=oc,
        fii_dii=fii_hist[0] if fii_hist else None,
        news=news_items,
        macro=macro,
        risk_state={
            "daily_loss_locked": _orchestrator.risk.daily_loss_locked,
            "remaining_intraday_options_risk": _orchestrator.risk.remaining_intraday_options_risk,
        },
        now_ist=datetime.now(IST),
    )
    return _multi_agent.evaluate(inp)


@app.get("/api/strategies/evaluate/{symbol}", dependencies=[Depends(verify_api_key)])
def evaluate_strategies(symbol: str, timeframe: str = "15m"):
    sym = symbol.strip().upper()
    q = _failover.get_quote(sym, allow_demo_preview=False)
    hist = _failover.get_historical_candles(sym, interval=timeframe, days=15)
    candles = hist.get("candles") or []
    if (len(candles) < 20 or hist.get("data_status") not in ("LIVE", "DELAYED")
            or hist.get("interval", timeframe) != timeframe
            or not q.executable_at(sym, datetime.now(IST), RISK_POLICY.MAX_DATA_STALENESS_SECONDS)):
        result = run_strategy_suite(sym, {"data_status": "UNAVAILABLE"}, MarketRegime.UNCERTAIN)
        return {**result, "data_status": "UNAVAILABLE", "reason": "Fresh quote and matching history required."}
    features = market_features(candles, q.ltp, hist["data_status"], timeframe)
    if not features:
        return run_strategy_suite(sym, {"data_status": "UNAVAILABLE"}, MarketRegime.UNCERTAIN)
    closes, highs, lows = ([float(c[k]) for c in candles] for k in ("close", "high", "low"))
    regime = _backtest_engine._classify_causal_regime(closes, highs, lows)
    return run_strategy_suite(sym, features, regime)


class BacktestRequest(BaseModel):
    symbol: str = "NIFTY"
    interval: str = "15m"
    days: int = 30
    walk_forward_folds: int = Field(default=3, ge=1, le=10)


@app.post("/api/backtest/run", dependencies=[Depends(verify_api_key)])
def run_backtest(req: BacktestRequest):
    sym = req.symbol.strip().upper()
    hist = _failover.get_historical_candles(sym, interval=req.interval, days=req.days)
    candles = hist.get("candles") or []
    returned_interval = hist.get("interval", req.interval)
    interval_matches = (returned_interval == req.interval)
    vmode = (
        "REAL_MARKET_DATA"
        if (hist.get("data_status") in ("LIVE", "DELAYED", "CACHED") and interval_matches)
        else "SYNTHETIC_TEST_ONLY"
    )
    if not interval_matches:
        # Never run an intraday strategy on a different provider interval and label
        # it as a valid requested-interval backtest.
        bt = _backtest_engine.run(sym, [], validation_mode="SYNTHETIC_TEST_ONLY")
        bt.limitations.append(
            f"Backtest skipped: requested {req.interval} candles, but provider returned {returned_interval}."
        )
        wf = _backtest_engine.run_walk_forward(
            sym, [], folds=req.walk_forward_folds, validation_mode="SYNTHETIC_TEST_ONLY"
        )
    else:
        bt = _backtest_engine.run(sym, candles, validation_mode=vmode)
        wf = _backtest_engine.run_walk_forward(
            sym,
            candles,
            folds=req.walk_forward_folds,
            validation_mode=vmode,
        )
    return {
        "symbol": sym,
        "requested_interval": req.interval,
        "returned_interval": returned_interval,
        "data_status": hist.get("data_status", "UNKNOWN"),
        "provider": hist.get("provider", "UNKNOWN"),
        "backtest": bt.to_dict(),
        "walk_forward": wf.to_dict(),
    }


@app.get("/api/learning/report", dependencies=[Depends(verify_api_key)])
def learning_report(period: str = "weekly"):
    trades = _ledger.get_all_trades()
    return _orchestrator.learning_engine.generate_periodic_report(trades, period=period)


@app.post("/api/risk/emergency-stop", dependencies=[Depends(verify_api_key)])
def trigger_emergency_stop(reason: str = "User triggered emergency stop"):
    _orchestrator.risk.trigger_emergency_stop(reason)
    _ledger.save_state("emergency_stop_state", {"active": True, "reason": reason})
    _ledger.append_audit_log("EMERGENCY_STOP", {"reason": reason})
    _notifier.send_emergency_stop(reason, datetime.now(IST).strftime("%Y-%m-%d"))
    return {"emergency_stop_active": True, "reason": reason}


@app.post("/api/risk/clear-emergency-stop", dependencies=[Depends(verify_api_key)])
def clear_emergency_stop():
    _orchestrator.risk.clear_emergency_stop()
    _ledger.save_state("emergency_stop_state", {"active": False, "reason": ""})
    _ledger.append_audit_log("EMERGENCY_STOP_CLEARED", {})
    return {"emergency_stop_active": False, "autonomy_paused": bool(_orchestrator.control.emergency_pause)}


# --- Historical Market Replay Mode (Strictly Isolated from Live Paper Ledger) ---
_replay_manager = MarketReplayManager()


class ReplayResetRequest(BaseModel):
    warmup_bars: int = Field(default=20, ge=0, le=100)


class ReplayStepRequest(BaseModel):
    bars: int = Field(default=1, ge=1, le=50)


class ReplayRunRequest(BaseModel):
    max_bars: int = Field(default=120, ge=1, le=500)


class ReplaySpeedRequest(BaseModel):
    speed: float = Field(default=2.0, ge=0.25, le=100.0)


@app.get("/api/replay/status", dependencies=[Depends(verify_api_key)])
def replay_status():
    return _replay_manager.get_status()


@app.post("/api/replay/reset", dependencies=[Depends(verify_api_key)])
def replay_reset(req: ReplayResetRequest):
    return _replay_manager.reset(warmup_bars=req.warmup_bars)


@app.post("/api/replay/step", dependencies=[Depends(verify_api_key)])
def replay_step(req: ReplayStepRequest):
    return _replay_manager.step(bars=req.bars)


@app.post("/api/replay/run", dependencies=[Depends(verify_api_key)])
def replay_run(req: ReplayRunRequest):
    return _replay_manager.run_to_completion(max_bars=req.max_bars)


@app.post("/api/replay/speed", dependencies=[Depends(verify_api_key)])
def replay_speed(req: ReplaySpeedRequest):
    return _replay_manager.set_speed(req.speed)


@app.websocket("/ws/quotes")
async def ws_quotes(websocket: WebSocket):
    query_key = "" if is_production_env() else (websocket.query_params.get("api_key") or "")
    provided_key = websocket.headers.get("x-stockyari-api-key") or query_key
    if provided_key:
        if not is_authorized_api_key(provided_key):
            await websocket.close(code=1008)
            return
        await websocket.accept()
    else:
        await websocket.accept()
        try:
            auth_msg = await asyncio.wait_for(websocket.receive_json(), timeout=5.0)
            msg_key = auth_msg.get("api_key", "") if isinstance(auth_msg, dict) else ""
            if not is_authorized_api_key(msg_key):
                await websocket.close(code=1008)
                return
        except Exception:
            await websocket.close(code=1008)
            return
    try:
        while True:
            # A broker call blocks; run it in a thread so other requests are still served.
            quotes = await asyncio.to_thread(_failover.get_quotes, DEFAULT_UNIVERSE)
            await websocket.send_json({
                "data_status": _failover.active_data_status,
                "provider": _failover.active_provider,
                "quotes": {sym: _quote_for_app(q) for sym, q in quotes.items()},
            })
            await asyncio.sleep(5)
    except WebSocketDisconnect:
        pass


# --- Serve built React + Vite PWA in production ---
_FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if _FRONTEND_DIST.exists():
    assets_dir = _FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_pwa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API route not found")
        target = (_FRONTEND_DIST / full_path).resolve()
        if full_path and target.is_relative_to(_FRONTEND_DIST) and target.is_file():
            return FileResponse(str(target))
        return FileResponse(str(_FRONTEND_DIST / "index.html"))
