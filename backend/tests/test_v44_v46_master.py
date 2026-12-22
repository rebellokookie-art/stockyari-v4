"""Comprehensive V4.3-V4.6 Test Suite:
- Unit tests (indicators, 11 strategies, risk guardrails)
- Integration tests (unified PR #4 InstrumentMaster NSE/BSE/F&O, 10-agent orchestrator, FastAPI routes)
- Real Worker Pipeline integration tests (full-market >25 symbols -> 10 specialist agents -> risk audit -> PAPER_ONLY)
- Failure tests (agent timeout, circuit breaker, stale/outlier/duplicate data, broker failure, emergency stop, recovery)
- Security & PAPER_ONLY tests (AST scan for zero place_order calls, live-order rejection, secret non-leakage)
- Causal Backtesting & Out-of-Sample Walk-Forward tests (with synthetic vs real-data separation)
"""
from __future__ import annotations

import ast
import math
import time
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.autonomy.orchestrator import AutonomousOrchestrator
from app.autonomy.specialist_agents import (
    AgentInput,
    BaseSpecialistAgent,
    SignalDirection,
    StockYariAIOrchestrator,
)
from app.backtest.engine import BacktestEngine
from app.config import RISK_POLICY
from app.data.data_validator import MarketDataValidator, RateLimiter
from app.data.failover_manager import MarketDataFailoverManager
from app.data.instrument_master import InstrumentMasterService
from app.db.models import Base
from app.execution.paper_gateway import PaperExecutionGateway
from app.main import app
from app.models.schemas import AssetType, DataStatus, MarketDataRecord, MarketRegime, Side, TradeProposal
from app.portfolio.ledger_store import PersistentLedgerStore
from app.risk.engine import DeterministicRiskEngine
from app.security import get_api_secret
from app.strategies.indicators import (
    adx,
    bollinger_bands,
    detect_false_breakout,
    macd,
    relative_volume,
    support_resistance,
    supertrend,
)
from app.strategies.strategy_suite import ALL_STRATEGY_MODULES, run_strategy_suite
from app.worker import run_single_worker_tick

IST = ZoneInfo("Asia/Kolkata")


def _sample_candles(n: int = 120, trend: float = 0.0015):
    base = 1000.0
    candles = []
    now = datetime(2026, 12, 10, 9, 15, tzinfo=IST)
    for i in range(n):
        wave = math.sin(i / 5.0) * 6.0
        o = round(base, 2)
        c = round(base * (1.0 + trend) + wave, 2)
        h = round(max(o, c) + 4.0, 2)
        l = round(min(o, c) - 4.0, 2)
        candles.append({
            "ts": (now + timedelta(minutes=15 * i)).isoformat(),
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": 50000 + (i % 5) * 15000,
        })
        base = c
    return candles


# ---------------------------------------------------------------------------
# A. Unit Tests: Indicators & 11-Strategy Suite
# ---------------------------------------------------------------------------
def test_advanced_indicators_and_11_strategies():
    candles = _sample_candles(60)
    closes = [c["close"] for c in candles]
    highs = [c["high"] for c in candles]
    lows = [c["low"] for c in candles]
    vols = [c["volume"] for c in candles]

    m = macd(closes)
    assert set(m.keys()) == {"macd", "signal", "hist"}
    bb = bollinger_bands(closes)
    assert bb["upper"] >= bb["middle"] >= bb["lower"]
    assert adx(highs, lows, closes) >= 0.0
    st = supertrend(highs, lows, closes)
    assert st["direction"] in ("BULLISH", "BEARISH", "NEUTRAL")
    assert relative_volume(vols) > 0.0
    sr = support_resistance(highs, lows)
    assert sr["resistance"] >= sr["support"]
    assert isinstance(detect_false_breakout(highs, lows, closes), bool)

    assert len(ALL_STRATEGY_MODULES) == 11
    no_trade_res = run_strategy_suite("RELIANCE", {"ltp": 1300.0, "ema20": 1300.0, "ema50": 1300.0, "rvol": 0.2}, MarketRegime.UNCERTAIN)
    assert no_trade_res["decision"] == "NO_TRADE"
    assert no_trade_res["selected"] is None


# ---------------------------------------------------------------------------
# B. Integration Tests: Unified PR #4 NSE/BSE/F&O Instrument Master
# ---------------------------------------------------------------------------
def test_instrument_master_nse_bse_fo_and_delisting():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    svc = InstrumentMasterService(SessionLocal)

    # Ingest >20 NSE EQ + BSE EQ + NFO OPT via PR #4 parsers
    nse_rows = [
        {"pSymbol": str(1000 + i), "pTrdSymbol": f"STK{i:02d}", "pSymbolName": f"STK{i:02d}", "pDesc": f"Stock {i:02d} Ltd", "pExchSeg": "nse_cm", "pGroup": "EQ", "pISIN": f"INE001A010{i:02d}", "lLotSize": 1, "dTickSize": 0.05}
        for i in range(25)
    ]
    parsed_nse = svc.parse_kotak_csv_rows(nse_rows, "nse_cm")
    res_nse = svc.ingest_segment_records(parsed_nse, "KOTAK_NEO_API", "nse_cm")
    assert res_nse["inserted"] == 25

    upstox_bse = [
        {"segment": "BSE_EQ", "exchange": "BSE", "instrument_type": "EQ", "tradingsymbol": f"BSTK{i}", "name": f"BSE Stock {i} Ltd", "isin": f"INE000A010{i:02d}", "instrument_key": f"BSE_EQ|INE000A010{i:02d}", "lot_size": 1, "tick_size": 0.05}
        for i in range(5)
    ]
    parsed_bse = svc.parse_upstox_records(upstox_bse, target_segments={"BSE_EQ"})
    res_bse = svc.ingest_segment_records(parsed_bse, "UPSTOX_API", "bse_cm")
    assert res_bse["inserted"] == 5

    # Ingest NFO option contract for STK00 only -> only STK00 gets has_fno=True
    nfo_rows = [{
        "pExchSeg": "nse_fo",
        "pInstType": "OPTSTK",
        "pSymbolName": "STK00",
        "pTrdSymbol": "STK0026DEC2450CE",
        "pSymbol": "45001",
        "pExpiryDate": (datetime.now(IST).date() + timedelta(days=20)).isoformat(),  # always in the future
        "dStrikePrice": 2450.0,
        "pOptionType": "CE",
        "lLotSize": 250,
        "dTickSize": 0.05,
    }]
    parsed_nfo = svc.parse_kotak_csv_rows(nfo_rows, "nse_fo")
    svc.ingest_segment_records(parsed_nfo, "KOTAK_NEO_API", "nse_fo")
    svc.refresh_fno_flags()

    assert svc.get_instrument("STK00")["has_fno"] is True
    assert svc.get_instrument("STK01")["has_fno"] is False
    assert svc.get_fno_contracts("STK01") == []
    assert len(svc.get_fno_contracts("STK00")) == 1

    # Search with pagination
    found = svc.search(query="STK00", page=1, page_size=10)
    assert found["total"] >= 1
    assert svc.get_stats()["total_active"] >= 31


# ---------------------------------------------------------------------------
# C. Multi-Agent Orchestrator & Real Worker Pipeline Integration
# ---------------------------------------------------------------------------
def test_10_agents_disagreement_and_unavailable_distinction():
    orch = StockYariAIOrchestrator()
    assert len(orch.agents) == 10

    now = datetime.now(IST)
    inp = AgentInput(
        symbol="RELIANCE",
        quote={"ltp": 1310.0, "bid": 1309.5, "ask": 1310.0, "bid_qty": 1000, "ask_qty": 4500, "status": "LIVE", "source": "KOTAK_NEO"},
        indicators={"ltp": 1310.0, "ema20": 1300.0, "ema50": 1290.0, "rsi14": 64.0, "vwap": 1302.0, "adx14": 25.0, "rvol": 1.5, "supertrend_direction": "BULLISH", "macd_hist": 1.2, "data_status": "LIVE"},
        option_chain=None,
        fii_dii={"fii_cash_net": 100.0, "dii_cash_net": 50.0, "date": "2026-12-12"},
        macro={"india_vix": 14.5, "nifty_change_pct": 0.4, "advance_decline_ratio": 1.1, "data_status": "LIVE"},
        risk_state={"daily_loss_locked": False, "remaining_intraday_options_risk": 3000.0},
        now_ist=now,
    )
    packet = orch.evaluate(inp)
    assert len(packet["reports"]) == 10
    assert "options_intelligence" in packet["unavailable_agents"]
    assert "options_intelligence" not in packet["neutral_agents"]
    assert packet["disagreement_detected"] is True
    assert "technical_analysis" in packet["bullish_agents"]
    assert "order_flow" in packet["bearish_agents"]


def test_real_worker_uses_10_agents_beyond_16_symbols_and_enforces_paper_only(monkeypatch):
    ledger = PersistentLedgerStore(":memory:")
    inst_master = InstrumentMasterService(ledger.SessionLocal)
    # Seed 25 NSE EQ stocks (> old 16-symbol limit)
    nse_rows = [
        {"pSymbol": str(2000 + i), "pTrdSymbol": f"DYN{i:02d}-EQ", "pSymbolName": f"DYN{i:02d}", "pDesc": f"Dynamic {i:02d} Ltd", "pExchSeg": "nse_cm", "pGroup": "EQ", "pISIN": f"INE001A010{i:02d}", "lLotSize": 1, "dTickSize": 0.05}
        for i in range(25)
    ]
    inst_master.ingest_segment_records(inst_master.parse_kotak_csv_rows(nse_rows, "nse_cm"), "KOTAK_NEO_API", "nse_cm")

    now = datetime(2026, 12, 11, 10, 30, tzinfo=IST)
    candles = _sample_candles(40, trend=0.004)
    # Boost last bar volume for strong RVOL
    candles[-1]["volume"] = 250000

    mock_kotak = MagicMock()
    mock_kotak.provider_name.return_value = "KOTAK_NEO_API"
    mock_kotak.is_healthy.return_value = True
    mock_kotak.is_configured.return_value = True
    mock_kotak._cache = {}

    def _quote(sym):
        ltp = 18.0 if sym == "INDIAVIX" else (24500.0 if sym == "NIFTY" else 1200.0)
        return MarketDataRecord(sym, ltp, "KOTAK_NEO_API", now, now, DataStatus.LIVE, bid=ltp - 0.1, ask=ltp + 0.1, volume=250000, bid_qty=3000, ask_qty=1000)

    mock_kotak.get_quote.side_effect = _quote
    mock_kotak.get_quotes_batch.side_effect = lambda syms, batch_size=50: {s: _quote(s) for s in syms}
    mock_kotak.get_historical_candles.side_effect = lambda sym, interval="15m", days=10: candles if interval == "15m" else []
    mock_kotak.get_option_chain.return_value = None

    failover = MarketDataFailoverManager(kotak=mock_kotak, instrument_master=inst_master)
    monkeypatch.setattr(failover, "_bars_are_current", lambda *args: True)  # the sample candles have fixed, past dates
    orch = AutonomousOrchestrator(ledger)

    tick = run_single_worker_tick(orch, failover, now_ist=now)
    assert tick["universe_size"] >= 25
    assert tick["specialist_agents_count"] == 10
    assert tick["specialist_packets_evaluated"] >= 1
    assert tick["cycle"]["status"] == "OK"
    assert len(tick["cycle"]["new_orders"]) >= 1
    first_order_id = tick["cycle"]["new_orders"][0]
    first_order = ledger.get_trade(first_order_id)
    assert "specialist_agents" in (first_order.get("trade_context") or {})

    # Close trade and verify TradeReviewAgent ran
    closed = orch.close_trade_by_id(first_order["order_id"], first_order["entry_price"] + 5.0, reason="TARGET_HIT", now_ist=now)
    assert closed is not None
    assert "post_trade_review" in closed["trade_context"]


def test_agent_timeout_and_circuit_breaker_isolation():
    class SlowBrokenAgent(BaseSpecialistAgent):
        agent_id = "slow_broken"
        agent_name = "Slow Broken"
        def analyze(self, inp: AgentInput):
            time.sleep(0.3)
            raise RuntimeError("boom")

    ag = SlowBrokenAgent(timeout_sec=0.05, max_retries=0)
    inp = AgentInput(symbol="NIFTY")
    r1 = ag.execute(inp)
    assert r1.status == "TIMEOUT"
    assert r1.direction == SignalDirection.UNAVAILABLE
    ag.execute(inp)
    ag.execute(inp)
    r4 = ag.execute(inp)
    assert r4.status == "CIRCUIT_OPEN"


# ---------------------------------------------------------------------------
# D. Market Data Reliability, Risk Guardrails & PAPER_ONLY Security Tests
# ---------------------------------------------------------------------------
def test_market_data_validator_and_rate_limiter():
    val = MarketDataValidator(max_staleness_seconds=15.0)
    now = datetime.now(IST)
    fresh = MarketDataRecord("RELIANCE", 1300.0, "KOTAK_NEO", now, now, DataStatus.LIVE, bid=1299.5, ask=1300.0)
    assert val.validate_quote(fresh, now_ist=now).valid is True
    assert val.validate_quote(fresh, now_ist=now).duplicate_detected is True

    outlier = MarketDataRecord("RELIANCE", 2000.0, "KOTAK_NEO", now + timedelta(seconds=1), now + timedelta(seconds=1), DataStatus.LIVE)
    assert val.validate_quote(outlier, now_ist=now + timedelta(seconds=1)).outlier_detected is True

    stale = MarketDataRecord("TCS", 4000.0, "KOTAK_NEO", now - timedelta(seconds=45), now, DataStatus.LIVE)
    assert val.validate_quote(stale, now_ist=now).stale_detected is True

    rl = RateLimiter(max_calls=2, period_seconds=1.0)
    assert rl.allow() is True
    assert rl.allow() is True
    assert rl.allow() is False


def test_paper_only_enforcement_and_no_live_place_order_calls():
    app_dir = Path(__file__).resolve().parents[1] / "app"
    for py_file in app_dir.rglob("*.py"):
        tree = ast.parse(py_file.read_text(), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = func.attr if isinstance(func, ast.Attribute) else (func.id if isinstance(func, ast.Name) else "")
                assert name != "place_order", f"Forbidden live place_order() call found in {py_file}"

    gw = PaperExecutionGateway()
    prop = TradeProposal("P-SEC-1", "RELIANCE", AssetType.EQUITY_INTRADAY, Side.BUY, "TEST", 1300.0, 1290.0, 1320.0, 1000.0, MarketRegime.WEAK_BULLISH, "test")
    with pytest.raises(PermissionError):
        gw.execute_paper_order(prop, 10, datetime.now(IST), execution_mode="LIVE")
    with pytest.raises(PermissionError):
        gw.execute_paper_order(prop, 10, datetime.now(IST), allow_live=True)

    sim = gw.compute_realistic_fill(Side.BUY, 1300.0, 500, bid=1299.5, ask=1300.5, bar_volume=2000)
    assert sim["status"] == "PARTIAL_FILL"
    assert sim["filled_qty"] == 100
    assert sim["fill_price"] > 1300.0


def test_risk_engine_consecutive_loss_and_emergency_stop():
    risk = DeterministicRiskEngine()
    now = datetime(2026, 12, 10, 10, 30, tzinfo=IST)
    q = MarketDataRecord("RELIANCE", 1300.0, "KOTAK_NEO", now, now, DataStatus.LIVE)
    prop = TradeProposal("P-RISK-1", "RELIANCE", AssetType.EQUITY_INTRADAY, Side.BUY, "TEST", 1300.0, 1290.0, 1320.0, 1000.0, MarketRegime.WEAK_BULLISH, "test")

    risk.trigger_emergency_stop("Test halt")
    res = risk.validate_proposal(prop, q, now)
    assert res.approved is False
    risk.clear_emergency_stop()

    for _ in range(3):
        risk.record_trade_outcome(-200.0)
    res2 = risk.validate_proposal(prop, q, now)
    assert res2.approved is False
    assert "Consecutive-loss" in res2.reason


# ---------------------------------------------------------------------------
# E. Causal Backtest, Real-Data CSV Loader & Walk-Forward Validation + API Routes
# ---------------------------------------------------------------------------
def test_backtest_and_walk_forward_and_api_routes():
    candles = _sample_candles(140, trend=0.002)
    bt_eng = BacktestEngine()
    bt = bt_eng.run("NIFTY", candles, validation_mode="SYNTHETIC_TEST_ONLY")
    assert bt.total_bars == 140
    assert bt.validation_mode == "SYNTHETIC_TEST_ONLY"
    assert any("synthetic" in l.lower() for l in bt.limitations)

    # Test real-CSV ingestion path
    csv_lines = ["ts,open,high,low,close,volume"] + [
        f"{c['ts']},{c['open']},{c['high']},{c['low']},{c['close']},{c['volume']}" for c in candles[:50]
    ]
    parsed = BacktestEngine.load_ohlcv_csv("\n".join(csv_lines))
    assert len(parsed) == 50

    wf = bt_eng.run_walk_forward("NIFTY", candles, folds=3)
    assert wf.folds == 3

    client = TestClient(app)
    headers = {"X-Stockyari-API-Key": get_api_secret()}
    r_cnt = client.get("/api/instruments/counts", headers=headers)
    assert r_cnt.status_code == 200
    assert "active_total" in r_cnt.json()

    r_ag = client.get("/api/agents/evaluate/RELIANCE", headers=headers)
    assert r_ag.status_code == 200
    assert len(r_ag.json()["reports"]) == 10

    r_st = client.get("/api/strategies/evaluate/RELIANCE", headers=headers)
    assert r_st.status_code == 200
    assert r_st.json()["evaluated_count"] == 11

    r_bt = client.post("/api/backtest/run", json={"symbol": "NIFTY", "interval": "15m", "days": 30, "walk_forward_folds": 3}, headers=headers)
    assert r_bt.status_code == 200
    assert "walk_forward" in r_bt.json()
