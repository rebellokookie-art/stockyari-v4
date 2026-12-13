import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import asyncio
from fastapi import Depends, FastAPI, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from app.data.nse_calendar import is_nse_trading_day
from app.security import is_authorized_api_key, is_production_env

from app.alerts.telegram import TelegramNotifier
from app.autonomy.orchestrator import AutonomousOrchestrator
from app.autonomy.supervisor import CentralSupervisor
from app.config import APP_VERSION, RISK_POLICY
from app.data.failover_manager import CORE_BENCHMARK_SYMBOLS, MarketDataFailoverManager
from app.data.instrument_master import InstrumentMasterService
from app.models.schemas import AssetType, DataStatus, MarketDataRecord, MarketRegime, OptionLeg, Side, TradeProposal
from app.portfolio.ledger_store import PersistentLedgerStore
from app.strategies.indicators import atr, ema, rsi
from app.strategies.options import analyze_option_chain, black_scholes_greeks
from app.strategies.options_payoff import calculate_defined_risk_payoff
from app.strategies.options_engine import run_options_safety_suite
from app.strategies.stock_scanner import INDEX_EXCLUSIONS, ScannerFilter, StockScannerAgent
from app.worker import run_single_worker_tick

IST = ZoneInfo("Asia/Kolkata")

app = FastAPI(title="MY STOCK YAARI AI (STOCKYARI) V4", version=APP_VERSION)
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
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-Stockyari-API-Key"],
)

_ledger = PersistentLedgerStore(os.getenv("SQLITE_PATH", "stockyari_v4_ledger.db"))
_notifier = TelegramNotifier(ledger=_ledger)
_orchestrator = AutonomousOrchestrator(_ledger, notifier=_notifier)
_orchestrator.recover_and_reconcile_on_restart()
_failover = MarketDataFailoverManager()
_instrument_master = InstrumentMasterService(
    _ledger.SessionLocal,
    kotak_provider=_failover.kotak,
    upstox_provider=_failover.upstox,
)
_failover.set_instrument_master(_instrument_master)
_supervisor = CentralSupervisor()
_stock_scanner = StockScannerAgent()
_last_options_safety: Optional[Dict[str, Any]] = None
_audit_logs: List[Dict[str, Any]] = []


def _get_universe_symbols(limit: int = 50, offset: int = 0, exchange: Optional[str] = None) -> List[str]:
    open_syms = [t["symbol"] for t in _ledger.get_open_trades()] if _ledger.check_health() else []
    dynamic_syms = _failover.get_active_universe(limit=limit, offset=offset, exchange=exchange)
    return list(dict.fromkeys([*CORE_BENCHMARK_SYMBOLS, *open_syms, *dynamic_syms]))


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


class InstrumentSyncRequest(BaseModel):
    segments: Optional[List[str]] = None
    prefer_provider: str = "KOTAK"


class PaperTradeRequest(BaseModel):
    proposal_id: Optional[str] = None
    symbol: str = Field(min_length=1, max_length=24)
    asset_type: str = "EQUITY_INTRADAY"
    side: str = "BUY"
    strategy_name: str = "MANUAL_PAPER"
    entry_price: Optional[float] = Field(default=None, gt=0)
    stop_loss: float = Field(gt=0)
    target_price: float = Field(gt=0)
    proposed_risk: float = Field(default=1000.0, gt=0, le=3000.0)
    reasoning: str = "Mobile PWA paper trade"


class CloseTradeRequest(BaseModel):
    exit_price: Optional[float] = None
    reason: str = "MANUAL_EXIT"


class JournalRequest(BaseModel):
    order_id: Optional[str] = None
    symbol: str
    strategy_name: str = ""
    mistake_tag: str = "NONE"
    notes: str = ""
    net_pnl: float = 0.0


class SettingsRequest(BaseModel):
    settings: Dict[str, Any]


@app.get("/api/health")
def health():
    broker_status = _failover.get_status()
    heartbeat = _ledger.get_worker_heartbeat() if _ledger.check_health() else None
    return {
        "status": "ok",
        "version": APP_VERSION,
        "execution_mode": RISK_POLICY.EXECUTION_MODE,
        "paper_only": True,
        "db_healthy": _ledger.check_health(),
        "data_provider": broker_status["active_provider"],
        "data_mode": broker_status["data_status"],
        "last_successful_update_at": broker_status.get("last_successful_update_at"),
        "instrument_universe": broker_status.get("instrument_master"),
        "combined_daily_risk_limit": RISK_POLICY.COMBINED_INTRADAY_OPTIONS_DAILY_RISK,
        "daily_warning_threshold": RISK_POLICY.DAILY_LOSS_WARNING_THRESHOLD,
        "swing_per_trade_risk_limit": RISK_POLICY.SWING_MAX_RISK_PER_TRADE,
        "worker_heartbeat": heartbeat,
    }


@app.get("/api/autonomy/status", dependencies=[Depends(verify_api_key)])
def autonomy_status():
    return _orchestrator.get_control_center_status()


@app.post("/api/autonomy/control", dependencies=[Depends(verify_api_key)])
def update_autonomy_control(payload: ControlUpdate):
    updates = payload.model_dump(exclude_none=True)
    for field, val in updates.items():
        setattr(_orchestrator.control, field, val)
    _ledger.append_audit_log("CONTROL_UPDATE", updates)
    _audit_logs.append({"ts": datetime.now(IST).isoformat(), "action": "CONTROL_UPDATE", "details": updates})
    return _orchestrator.get_control_center_status()


@app.post("/api/autonomy/pause", dependencies=[Depends(verify_api_key)])
def emergency_pause():
    _orchestrator.control.emergency_pause = True
    _ledger.append_audit_log("EMERGENCY_PAUSE", {})
    _audit_logs.append({"ts": datetime.now(IST).isoformat(), "action": "EMERGENCY_PAUSE"})
    return _orchestrator.get_control_center_status()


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
    _failover.active_data_status = "LIVE"
    return res


@app.post("/api/broker/upstox/token", dependencies=[Depends(verify_api_key)])
def set_upstox_token(req: UpstoxTokenRequest):
    if not req.access_token.strip():
        raise HTTPException(status_code=400, detail="Upstox access_token cannot be empty")
    _failover.upstox.set_access_token(req.access_token)
    _ledger.append_audit_log("UPSTOX_TOKEN_UPDATED", {"configured": True})
    return {"ok": True, "provider": _failover.upstox.provider_name(), "healthy": _failover.upstox.is_healthy()}


@app.get("/api/broker/status", dependencies=[Depends(verify_api_key)])
def broker_status():
    return _failover.get_status()


# --- Dynamic NSE/BSE Instrument Master Routes ---
@app.post("/api/instruments/sync", dependencies=[Depends(verify_api_key)])
def sync_instruments(req: Optional[InstrumentSyncRequest] = None):
    payload = req or InstrumentSyncRequest()
    res = _instrument_master.sync_all(segments=payload.segments, prefer_provider=payload.prefer_provider)
    _orchestrator.control.instrument_master_valid = _instrument_master.has_instruments()
    _ledger.append_audit_log("INSTRUMENT_MASTER_SYNC", {
        "fno_underlyings_count": res.get("fno_underlyings_count"),
        "total_active": res.get("stats", {}).get("total_active"),
    })
    return res


@app.get("/api/instruments/stats", dependencies=[Depends(verify_api_key)])
def instrument_stats():
    return _instrument_master.get_stats()


@app.get("/api/instruments/search", dependencies=[Depends(verify_api_key)])
def search_instruments(
    q: str = "",
    exchange: Optional[str] = None,
    instrument_type: Optional[str] = None,
    sector: Optional[str] = None,
    has_fno: Optional[bool] = None,
    active_only: bool = True,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
):
    return _instrument_master.search(
        query=q,
        exchange=exchange,
        instrument_type=instrument_type,
        sector=sector,
        has_fno=has_fno,
        active_only=active_only,
        page=page,
        page_size=page_size,
    )


@app.get("/api/instruments/fno/{underlying}", dependencies=[Depends(verify_api_key)])
def fno_contracts(
    underlying: str,
    exchange: Optional[str] = None,
    expiry: Optional[str] = None,
    instrument_type: Optional[str] = None,
    option_type: Optional[str] = None,
):
    und = underlying.strip().upper()
    contracts = _instrument_master.get_fno_contracts(
        underlying=und,
        exchange=exchange,
        expiry=expiry,
        instrument_type=instrument_type,
        option_type=option_type,
    )
    return {
        "underlying": und,
        "has_fno": len(contracts) > 0,
        "expiries": _instrument_master.get_expiries(und, exchange=exchange),
        "lot_size": contracts[0]["lot_size"] if contracts else None,
        "count": len(contracts),
        "contracts": contracts[:200],
    }


# --- Market Data, Charts, Options & Scanner ---
@app.get("/api/market/quotes", dependencies=[Depends(verify_api_key)])
def market_quotes(
    symbols: Optional[str] = None,
    exchange: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
):
    if symbols:
        sym_list = [s.strip().upper() for s in symbols.split(",") if s.strip()]
    else:
        offset = (page - 1) * page_size
        sym_list = _get_universe_symbols(limit=page_size, offset=offset, exchange=exchange)
    quotes = _failover.get_quotes_batch(sym_list, allow_demo_preview=True, batch_size=50)
    return {
        "data_status": _failover.active_data_status,
        "provider": _failover.active_provider,
        "last_successful_update_at": _failover.last_successful_update_at,
        "page": page,
        "page_size": page_size,
        "quotes": {
            sym: {
                "symbol": q.symbol,
                "ltp": q.ltp,
                "source": q.source,
                "status": "DEMO_SAMPLE" if q.status == DataStatus.SAMPLE else q.status.value,
                "bid": q.bid,
                "ask": q.ask,
                "volume": q.volume,
                "exchange_timestamp": q.exchange_timestamp.isoformat(),
                "last_updated_at": (q.last_updated_at or q.received_timestamp).isoformat(),
                "delay_seconds": round(q.delay_seconds, 2),
            }
            for sym, q in quotes.items()
        },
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
        },
    }


@app.get("/api/market/option-chain/{symbol}", dependencies=[Depends(verify_api_key)])
def option_chain(symbol: str = "NIFTY", expiry: Optional[str] = None):
    sym = symbol.upper()
    raw = _failover.get_option_chain(sym, expiry=expiry)
    chain = raw.get("chain", [])
    analytics = analyze_option_chain(chain) if chain else {}
    spot = raw.get("spot") or (chain[len(chain) // 2]["strike"] if chain else 0.0)
    atm = min(chain, key=lambda r: abs(r["strike"] - spot)) if (chain and spot > 0) else None
    atm_iv = (float(atm.get("ce_iv") or 14.0) / 100.0) if atm else 0.14
    greeks = black_scholes_greeks(spot, atm["strike"], 7 / 365.0, 0.07, max(0.05, atm_iv), "CE") if atm else {}
    raw_lot = (atm.get("lot_size") if atm else None) or raw.get("lot_size")
    if not raw_lot and _instrument_master.has_instruments():
        raw_lot = _instrument_master.get_lot_size(sym)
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
    return {
        **raw,
        "lot_size": lot_sz,
        "is_demo_sample": raw.get("data_status") == "DEMO_SAMPLE",
        "analytics": analytics,
        "atm_ce_greeks": greeks,
        "sample_spread_payoff": payoff,
    }


@app.get("/api/scanner/run", dependencies=[Depends(verify_api_key)])
def run_scanner(
    exchange: Optional[str] = None,
    instrument_type: Optional[str] = None,
    sector: Optional[str] = None,
    min_price: Optional[float] = None,
    max_price: Optional[float] = None,
    min_volume: Optional[int] = None,
    min_rvol: Optional[float] = None,
    market_cap_tier: Optional[str] = None,
    signal_type: Optional[str] = None,
    has_fno_only: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
):
    flt = ScannerFilter(
        exchange=exchange,
        instrument_type=instrument_type,
        sector=sector,
        min_price=min_price,
        max_price=max_price,
        min_volume=min_volume,
        min_rvol=min_rvol,
        market_cap_tier=market_cap_tier,
        signal_types=[s.strip().upper() for s in signal_type.split(",") if s.strip()] if signal_type else None,
        has_fno_only=has_fno_only,
        page=page,
        page_size=page_size,
    )
    scan_res = _stock_scanner.scan_full_market(
        failover=_failover,
        instrument_master=_instrument_master,
        filters=flt,
        now_ist=datetime.now(IST),
    )
    ranked_alerts = scan_res["alerts"]
    setups = [
        {
            "symbol": a["symbol"],
            "exchange": a.get("exchange", "NSE"),
            "instrument_type": a.get("instrument_type", "EQUITY"),
            "sector": a.get("sector"),
            "has_fno": a.get("has_fno", False),
            "ltp": a["entry_price"],
            "data_status": a["data_status"],
            "bias": "BULLISH" if a["direction"] == "BUY" else "BEARISH",
            "ema_9": a["ema_9"],
            "ema_21": a["ema_21"],
            "rsi_14": a["rsi_14"],
            "signals": a.get("signals", []),
            "suggested_strategy": a["breakout_type"],
            "stop_loss": a["stop_loss"],
            "target_price": a["target_1"],
        }
        for a in ranked_alerts
    ]
    _supervisor.record_cycle_success("stock_scanner", signals_count=len(ranked_alerts))
    for alert in ranked_alerts:
        if alert.get("quality_score", 0) >= 80:
            _notifier.send_opportunity_alert(alert)
    return {
        "data_status": _failover.active_data_status,
        "provider": _failover.active_provider,
        "last_successful_update_at": _failover.last_successful_update_at,
        "total_universe": scan_res["total_universe"],
        "candidates_evaluated": scan_res["candidates_evaluated"],
        "total_alerts": scan_res["total_alerts"],
        "page": scan_res["page"],
        "page_size": scan_res["page_size"],
        "setups": setups,
        "alerts": ranked_alerts,
    }


# --- Paper Trading Execution & Portfolio ---
@app.post("/api/paper/execute", dependencies=[Depends(verify_api_key)])
def execute_paper_trade(req: PaperTradeRequest):
    now = datetime.now(IST)
    sym = req.symbol.upper()
    if _instrument_master.has_instruments() and sym not in INDEX_EXCLUSIONS:
        inst = _instrument_master.get_instrument(sym)
        if not inst or not inst.get("is_active") or not inst.get("is_valid"):
            raise HTTPException(
                status_code=400,
                detail=f"Instrument {sym} is invalid, delisted, or unmapped and excluded from trading signals.",
            )
    quote = _failover.get_quote(sym, allow_demo_preview=True)
    entry_px = req.entry_price if (req.entry_price and req.entry_price > 0) else quote.ltp

    prop = TradeProposal(
        proposal_id=req.proposal_id or f"PWA-{sym}-{now.strftime('%Y%m%d%H%M%S%f')}",
        symbol=sym,
        asset_type=AssetType(req.asset_type),
        side=Side(req.side),
        strategy_name=req.strategy_name,
        entry_price=entry_px,
        stop_loss=req.stop_loss,
        target_price=req.target_price,
        proposed_risk=req.proposed_risk,
        market_regime=MarketRegime.STRONG_BULLISH if req.side == "BUY" else MarketRegime.STRONG_BEARISH,
        reasoning=req.reasoning,
    )
    is_trading_day, _ = is_nse_trading_day(now)
    res = _orchestrator.execute_validated_proposal(prop, quote, now, is_holiday=not is_trading_day)
    if not res.get("approved"):
        raise HTTPException(status_code=400, detail=res.get("reason", "Rejected by DeterministicRiskEngine"))
    return res


@app.post("/api/paper/close/{order_id}", dependencies=[Depends(verify_api_key)])
def close_paper_trade(order_id: str, req: CloseTradeRequest):
    trade = _ledger.get_trade(order_id)
    if not trade:
        raise HTTPException(status_code=404, detail="Trade not found")
    q = _failover.get_quote(trade["symbol"], allow_demo_preview=False)
    valid_q = q.status in (DataStatus.LIVE, DataStatus.DELAYED) and q.ltp > 0 and q.delay_seconds <= RISK_POLICY.MAX_DATA_STALENESS_SECONDS
    if req.exit_price and req.exit_price > 0:
        exit_px = req.exit_price
    elif valid_q:
        exit_px = q.ltp
    else:
        raise HTTPException(
            status_code=400,
            detail="No live or cached market quote available for exit; provide an explicit exit_price.",
        )
    closed = _orchestrator.close_trade_by_id(order_id, exit_px, reason=req.reason)
    if not closed:
        raise HTTPException(status_code=400, detail="Trade is already closed")
    return {"trade": closed}


@app.post("/api/paper/square-off", dependencies=[Depends(verify_api_key)])
def emergency_square_off():
    open_syms = [t["symbol"] for t in _ledger.get_open_trades()]
    syms = list(dict.fromkeys([*CORE_BENCHMARK_SYMBOLS, *open_syms]))
    quotes = _failover.get_quotes_batch(syms, allow_demo_preview=False)
    closed_ids = _orchestrator.force_square_off_intraday(quotes)
    return {"squared_off_order_ids": closed_ids, "count": len(closed_ids)}


@app.get("/api/trades", dependencies=[Depends(verify_api_key)])
def list_trades():
    return {"trades": _ledger.get_all_trades()}


@app.get("/api/portfolio/summary", dependencies=[Depends(verify_api_key)])
def portfolio_summary():
    open_syms = [t["symbol"] for t in _ledger.get_open_trades()] if _ledger.check_health() else []
    syms = list(dict.fromkeys([*CORE_BENCHMARK_SYMBOLS, *open_syms]))
    quotes = _failover.get_quotes_batch(syms, allow_demo_preview=True)
    return _orchestrator.get_portfolio_summary(quotes)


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


@app.get("/api/settings", dependencies=[Depends(verify_api_key)])
def get_settings():
    return {"settings": _ledger.get_settings()}


@app.post("/api/settings", dependencies=[Depends(verify_api_key)])
def update_settings(req: SettingsRequest):
    for k, v in req.settings.items():
        _ledger.save_setting(k, v)
    return {"settings": _ledger.get_settings()}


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

    oc = _failover.get_option_chain(sym, allow_demo_preview=False)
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
    if not chain_lot and _instrument_master.has_instruments():
        chain_lot = _instrument_master.get_lot_size(sym)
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
    is_trading_day, _ = is_nse_trading_day(now)
    res = _orchestrator.execute_validated_proposal(prop, quote, now, is_holiday=not is_trading_day)
    if not res.get("approved"):
        raise HTTPException(status_code=400, detail=res.get("reason", "Rejected by DeterministicRiskEngine"))
    return {**res, "payoff": payoff}


@app.get("/api/supervisor/overview", dependencies=[Depends(verify_api_key)])
def supervisor_overview():
    syms = _get_universe_symbols(limit=25)
    quotes = _failover.get_quotes_batch(syms, allow_demo_preview=True)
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
    syms = _get_universe_symbols(limit=25)
    quotes = _failover.get_quotes_batch(syms, allow_demo_preview=True)
    summary = _orchestrator.get_portfolio_summary(quotes)
    overview = _supervisor.build_overview(_ledger.get_all_trades(), quotes, summary, _last_options_safety)
    ok = _notifier.send_daily_performance_report(overview["portfolio"], overview["agents"], now.strftime("%Y-%m-%d"))
    return {"ok": ok, "trade_date": now.strftime("%Y-%m-%d"), "agents_reported": len(overview["agents"])}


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
            syms = _get_universe_symbols(limit=25)
            quotes = _failover.get_quotes_batch(syms, allow_demo_preview=True)
            await websocket.send_json({
                "data_status": _failover.active_data_status,
                "provider": _failover.active_provider,
                "last_successful_update_at": _failover.last_successful_update_at,
                "quotes": {
                    s: {
                        "symbol": q.symbol,
                        "ltp": q.ltp,
                        "status": "DEMO_SAMPLE" if q.status == DataStatus.SAMPLE else q.status.value,
                        "last_updated_at": (q.last_updated_at or q.received_timestamp).isoformat(),
                    }
                    for s, q in quotes.items()
                },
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
        target = _FRONTEND_DIST / full_path
        if full_path and target.is_file():
            return FileResponse(str(target))
        return FileResponse(str(_FRONTEND_DIST / "index.html"))
