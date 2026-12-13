"""Comprehensive V4.3-V4.6 Test Suite:
- Unit tests (indicators, 11 strategies, risk guardrails)
- Integration tests (InstrumentMaster NSE/BSE/F&O, 10-agent orchestrator, FastAPI routes)
- Failure tests (agent timeout, circuit breaker, stale/outlier/duplicate data)
- Security & PAPER_ONLY tests (AST scan for zero place_order calls, live-order rejection)
- Causal Backtesting & Out-of-Sample Walk-Forward tests
"""
from __future__ import annotations

import ast
import math
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.autonomy.specialist_agents import (
    AgentInput,
    BaseSpecialistAgent,
    SignalDirection,
    StockYariAIOrchestrator,
)
from app.backtest.engine import BacktestEngine
from app.config import RISK_POLICY
from app.data.data_validator import MarketDataValidator, RateLimiter
from app.data.instrument_master import InstrumentMasterService
from app.db.models import Base
from app.execution.paper_gateway import PaperExecutionGateway
from app.main import app
from app.models.schemas import AssetType, DataStatus, MarketDataRecord, MarketRegime, Side, TradeProposal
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
    # Unfavorable / low-liquidity features must yield WAIT / NO_TRADE, never forced trade
    no_trade_res = run_strategy_suite("RELIANCE", {"ltp": 1300.0, "ema20": 1300.0, "ema50": 1300.0, "rvol": 0.2}, MarketRegime.UNCERTAIN)
    assert no_trade_res["decision"] == "NO_TRADE"
    assert no_trade_res["selected"] is None


# ---------------------------------------------------------------------------
# B. Integration Tests: Dynamic NSE/BSE Instrument Master
# ---------------------------------------------------------------------------
def test_instrument_master_nse_bse_fo_and_delisting():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    svc = InstrumentMasterService(SessionLocal)

    seed_res = svc.seed_baseline_universe()
    assert seed_res["counts_by_exchange_segment"]["by_exchange_segment"]["NSE:EQ"] > 12  # Removed 12-stock limit
    assert seed_res["counts_by_exchange_segment"]["by_exchange_segment"]["BSE:EQ"] >= 4

    # Ingest NSE CSV with 1 F&O eligible and 1 Cash-only stock
    csv_text = (
        "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, PAID UP VALUE, MARKET LOT, ISIN NUMBER, FACE VALUE\n"
        "PERSISTENT,Persistent Systems Limited,EQ,06-APR-2010,10,1,INE262H01021,5\n"
        "SMALLCAPX,Smallcap Test Ltd,EQ,01-JAN-2020,10,1,INE999Z01011,10\n"
    )
    ing = svc.ingest_nse_equity_csv(csv_text, fo_symbols={"PERSISTENT"})
    assert ing["inserted"] == 2
    assert svc.is_fo_eligible("PERSISTENT") is True
    assert svc.is_fo_eligible("SMALLCAPX") is False

    # Search by company name & symbol
    found = svc.search(query="Persistent")
    assert len(found) == 1 and found[0]["symbol"] == "PERSISTENT"

    # Non-F&O stock has no F&O contracts
    assert svc.get_fo_contracts("SMALLCAPX") == []

    # Ingest actual Kotak F&O option contract and verify
    svc.ingest_kotak_scrip_master([{
        "pExchSeg": "nse_fo",
        "pInstrumentType": "OPTIDX",
        "pSymbolName": "NIFTY",
        "pTrdSymbol": "NIFTY26DEC24500CE",
        "pSymbol": "45001",
        "pExpiryDate": "2026-12-31",
        "dStrikePrice": 24500.0,
        "pOptionType": "CE",
        "lLotSize": 75,
        "dTickSize": 0.05,
    }])
    contracts = svc.get_fo_contracts("NIFTY", segment="OPT")
    assert len(contracts) == 1
    assert contracts[0]["strike"] == 24500.0


# ---------------------------------------------------------------------------
# C. Multi-Agent Orchestrator: 10 Agents, Disagreement, UNAVAILABLE vs NEUTRAL, Failure Isolation
# ---------------------------------------------------------------------------
def test_10_agents_disagreement_and_unavailable_distinction():
    orch = StockYariAIOrchestrator()
    assert len(orch.agents) == 10

    now = datetime.now(IST)
    inp = AgentInput(
        symbol="RELIANCE",
        quote={"ltp": 1310.0, "bid": 1309.5, "ask": 1310.0, "bid_qty": 1000, "ask_qty": 4500, "status": "LIVE", "source": "KOTAK_NEO"},
        indicators={"ltp": 1310.0, "ema20": 1300.0, "ema50": 1290.0, "rsi14": 64.0, "vwap": 1302.0, "adx14": 25.0, "rvol": 1.5, "supertrend_direction": "BULLISH", "macd_hist": 1.2, "data_status": "LIVE"},
        option_chain=None,  # Deliberately missing -> must be UNAVAILABLE, NOT NEUTRAL
        fii_dii={"fii_cash_net": 100.0, "dii_cash_net": 50.0, "date": "2026-12-12"},
        macro={"india_vix": 14.5, "nifty_change_pct": 0.4, "advance_decline_ratio": 1.1, "data_status": "LIVE"},
        risk_state={"daily_loss_locked": False, "remaining_intraday_options_risk": 3000.0},
        now_ist=now,
    )
    packet = orch.evaluate(inp)
    assert len(packet["reports"]) == 10
    assert "options_intelligence" in packet["unavailable_agents"]
    assert "options_intelligence" not in packet["neutral_agents"]
    # Technical is BULLISH, OrderFlow is BEARISH -> disagreement preserved!
    assert packet["disagreement_detected"] is True
    assert "technical_analysis" in packet["bullish_agents"]
    assert "order_flow" in packet["bearish_agents"]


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
# D. Market Data Reliability & Risk Guardrails & PAPER_ONLY Security Tests
# ---------------------------------------------------------------------------
def test_market_data_validator_and_rate_limiter():
    val = MarketDataValidator(max_staleness_seconds=15.0)
    now = datetime.now(IST)
    fresh = MarketDataRecord("RELIANCE", 1300.0, "KOTAK_NEO", now, now, DataStatus.LIVE, bid=1299.5, ask=1300.0)
    assert val.validate_quote(fresh, now_ist=now).valid is True

    # Duplicate tick warning
    dup_rep = val.validate_quote(fresh, now_ist=now)
    assert dup_rep.duplicate_detected is True

    # Outlier jump (>20%) rejected
    outlier = MarketDataRecord("RELIANCE", 2000.0, "KOTAK_NEO", now + timedelta(seconds=1), now + timedelta(seconds=1), DataStatus.LIVE)
    assert val.validate_quote(outlier, now_ist=now + timedelta(seconds=1)).outlier_detected is True

    # Stale LIVE rejected
    stale = MarketDataRecord("TCS", 4000.0, "KOTAK_NEO", now - timedelta(seconds=45), now, DataStatus.LIVE)
    assert val.validate_quote(stale, now_ist=now).stale_detected is True

    # Rate limiter
    rl = RateLimiter(max_calls=2, period_seconds=1.0)
    assert rl.allow() is True
    assert rl.allow() is True
    assert rl.allow() is False


def test_paper_only_enforcement_and_no_live_place_order_calls():
    # 1. Static AST check across entire backend/app for zero live place_order() calls
    app_dir = Path(__file__).resolve().parents[1] / "app"
    for py_file in app_dir.rglob("*.py"):
        tree = ast.parse(py_file.read_text(), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = func.attr if isinstance(func, ast.Attribute) else (func.id if isinstance(func, ast.Name) else "")
                assert name != "place_order", f"Forbidden live place_order() call found in {py_file}"

    # 2. PaperExecutionGateway rejects non-paper orders
    gw = PaperExecutionGateway()
    prop = TradeProposal("P-SEC-1", "RELIANCE", AssetType.EQUITY_INTRADAY, Side.BUY, "TEST", 1300.0, 1290.0, 1320.0, 1000.0, MarketRegime.WEAK_BULLISH, "test")
    with pytest.raises(PermissionError):
        gw.execute_paper_order(prop, 10, datetime.now(IST), execution_mode="LIVE")
    with pytest.raises(PermissionError):
        gw.execute_paper_order(prop, 10, datetime.now(IST), allow_live=True)

    # 3. Realistic fill simulation models slippage & partial fills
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
# E. Causal Backtest & Walk-Forward Validation + API Routes
# ---------------------------------------------------------------------------
def test_backtest_and_walk_forward_and_api_routes():
    candles = _sample_candles(140, trend=0.002)
    bt_eng = BacktestEngine()
    bt = bt_eng.run("NIFTY", candles)
    assert bt.total_bars == 140
    wf = bt_eng.run_walk_forward("NIFTY", candles, folds=3)
    assert wf.folds == 3

    client = TestClient(app)
    headers = {"X-Stockyari-API-Key": get_api_secret()}
    r_cnt = client.get("/api/instruments/counts", headers=headers)
    assert r_cnt.status_code == 200
    assert r_cnt.json()["active_total"] > 20

    r_ag = client.get("/api/agents/evaluate/RELIANCE", headers=headers)
    assert r_ag.status_code == 200
    assert len(r_ag.json()["reports"]) == 10

    r_st = client.get("/api/strategies/evaluate/RELIANCE", headers=headers)
    assert r_st.status_code == 200
    assert r_st.json()["evaluated_count"] == 11

    r_bt = client.post("/api/backtest/run", json={"symbol": "NIFTY", "interval": "15m", "days": 30, "walk_forward_folds": 3}, headers=headers)
    assert r_bt.status_code == 200
    assert "walk_forward" in r_bt.json()
