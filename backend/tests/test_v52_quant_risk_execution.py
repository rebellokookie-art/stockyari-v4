from __future__ import annotations

import math
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.autonomy.orchestrator import AutonomousOrchestrator
from app.backtest.engine import BacktestEngine
from app.execution.paper_gateway import PaperExecutionGateway
from app.models.schemas import (
    AssetType,
    DataStatus,
    MarketDataRecord,
    MarketRegime,
    OptionLeg,
    Side,
    TradeProposal,
)
from app.portfolio.india_charges import calculate_indian_charges
from app.portfolio.ledger_store import PersistentLedgerStore
from app.risk.engine import DeterministicRiskEngine
from app.strategies.indicators import adx, atr, rsi, supertrend, vwap
from app.strategies.options_engine import (
    evaluate_option_legs_mtm,
    generate_options_candidates,
    settle_option_spread_at_expiry,
    validate_option_chain_payload,
)

IST = ZoneInfo("Asia/Kolkata")


def test_paper_gateway_blocks_zero_displayed_liquidity_and_avoids_double_slippage():
    gw = PaperExecutionGateway()
    now = datetime(2026, 4, 15, 10, 30, tzinfo=IST)
    prop = TradeProposal(
        proposal_id="GW-ZERO-DEPTH",
        symbol="RELIANCE",
        asset_type=AssetType.EQUITY_INTRADAY,
        side=Side.BUY,
        strategy_name="ORB",
        entry_price=2500.0,
        stop_loss=2480.0,
        target_price=2540.0,
        proposed_risk=1000.0,
        market_regime=MarketRegime.STRONG_BULLISH,
        reasoning="Test depth",
    )
    rejected = gw.execute_paper_order(prop, 50, now, displayed_qty=0)
    assert rejected.status == "REJECTED"
    assert rejected.quantity == 0

    prop2 = TradeProposal(
        proposal_id="GW-REALISTIC-SLIP",
        symbol="RELIANCE",
        asset_type=AssetType.EQUITY_INTRADAY,
        side=Side.BUY,
        strategy_name="ORB",
        entry_price=2500.0,
        stop_loss=2480.0,
        target_price=2540.0,
        proposed_risk=1000.0,
        market_regime=MarketRegime.STRONG_BULLISH,
        reasoning="Test charges",
    )
    filled = gw.execute_paper_order(
        prop2,
        20,
        now,
        realistic_simulation=True,
        market_quote={"bid": 2499.5, "ask": 2500.5, "volume": 200_000},
        displayed_qty=100,
    )
    assert filled.status == "FILLED"
    expected_statutory = calculate_indian_charges(
        AssetType.EQUITY_INTRADAY.value, filled.fill_price * filled.quantity, 2540.0 * filled.quantity
    )["total_charges"]
    assert filled.estimated_charges == pytest.approx(expected_statutory, abs=0.05)


def test_options_engine_rejects_crossed_book_bounds_target_and_settles_at_expiry():
    now = datetime(2026, 4, 15, 11, 0, tzinfo=IST)
    crossed_chain = {
        "data_status": "LIVE",
        "spot": 22500.0,
        "expiry": "2026-04-30",
        "lot_size": 75,
        "chain": [
            {"strike": 22400, "ce_ltp": 180.0, "ce_bid": 185.0, "ce_ask": 180.0, "pe_ltp": 60.0, "ce_oi": 100000, "pe_oi": 150000, "ce_iv": 15.0, "pe_iv": 15.0},
            {"strike": 22500, "ce_ltp": 120.0, "ce_bid": 125.0, "ce_ask": 120.0, "pe_ltp": 105.0, "ce_oi": 120000, "pe_oi": 180000, "ce_iv": 15.0, "pe_iv": 15.0},
            {"strike": 22600, "ce_ltp": 70.0, "ce_bid": 72.0, "ce_ask": 70.0, "pe_ltp": 170.0, "ce_oi": 150000, "pe_oi": 110000, "ce_iv": 15.0, "pe_iv": 15.0},
        ],
    }
    ok, _reason, rows, *_ = validate_option_chain_payload(crossed_chain, now)
    assert ok is False

    valid_chain = {
        "data_status": "LIVE",
        "spot": 22500.0,
        "expiry": "2026-04-30",
        "lot_size": 75,
        "chain": [
            {"strike": 22400, "ce_ltp": 160.0, "ce_bid": 159.0, "ce_ask": 161.0, "pe_ltp": 55.0, "pe_bid": 54.0, "pe_ask": 56.0, "ce_oi": 100000, "pe_oi": 200000, "ce_iv": 15.0, "pe_iv": 15.0},
            {"strike": 22500, "ce_ltp": 95.0, "ce_bid": 94.0, "ce_ask": 96.0, "pe_ltp": 95.0, "pe_bid": 94.0, "pe_ask": 96.0, "ce_oi": 120000, "pe_oi": 220000, "ce_iv": 15.0, "pe_iv": 15.0},
            {"strike": 22600, "ce_ltp": 78.0, "ce_bid": 77.0, "ce_ask": 79.0, "pe_ltp": 155.0, "pe_bid": 154.0, "pe_ask": 156.0, "ce_oi": 150000, "pe_oi": 110000, "ce_iv": 15.0, "pe_iv": 15.0},
        ],
    }
    cands = generate_options_candidates("NIFTY", valid_chain, MarketRegime.STRONG_BULLISH, now, 3000.0)
    assert len(cands) == 1
    c = cands[0]
    assert c["entry_price"] < c["target_price"] <= 100.0 * 0.95

    mtm = evaluate_option_legs_mtm(c["option_legs"], valid_chain["chain"])
    assert mtm["valid"] is True

    # Bull Call Spread 22500/22600 settles cleanly at expiry
    settled = settle_option_spread_at_expiry(c["option_legs"], 22650.0)
    assert settled["valid"] is True
    assert settled["settled_pnl"] > 0

    # Orchestrator executes when validated option_chain is attached
    ledger = PersistentLedgerStore(":memory:")
    orch = AutonomousOrchestrator(ledger)
    prop = TradeProposal(
        proposal_id=c["proposal_id"],
        symbol="NIFTY",
        asset_type=AssetType.OPTIONS,
        side=c["side"],
        strategy_name=c["strategy_name"],
        entry_price=c["entry_price"],
        stop_loss=c["stop_loss"],
        target_price=c["target_price"],
        proposed_risk=c["max_theoretical_loss"],
        market_regime=MarketRegime.STRONG_BULLISH,
        reasoning=c["reasoning"],
        option_legs=c["option_legs"],
        max_theoretical_loss=c["max_theoretical_loss"],
        lot_size=c["lot_size"],
        trade_context={"option_chain": valid_chain},
    )
    q = MarketDataRecord("NIFTY", 22500.0, "KOTAK_NEO_API", now - timedelta(seconds=1), now, DataStatus.LIVE)
    res = orch.execute_validated_proposal(prop, q, now)
    assert res["approved"] is True

    # Monitor WITHOUT option_chains must NOT mistake spot=22500 for spread target
    assert orch._monitor_open_positions(now + timedelta(minutes=1), {"NIFTY": q}) == []
    # Monitor WITH updated option chain showing target reached exits cleanly at spread mark
    target_chain = {
        "data_status": "LIVE",
        "chain": [
            {"strike": 22500, "ce_ltp": 175.0, "pe_ltp": 40.0},
            {"strike": 22600, "ce_ltp": 85.0, "pe_ltp": 150.0},
        ],
    }
    exits = orch._monitor_open_positions(now + timedelta(minutes=5), {"NIFTY": q}, option_chains={"NIFTY": target_chain})
    assert len(exits) == 1
    assert "TARGET_HIT" in exits[0]


def test_risk_engine_swing_max_rr_and_holiday_guard():
    engine = DeterministicRiskEngine()
    good_day = datetime(2026, 4, 15, 11, 0, tzinfo=IST)
    holiday = datetime(2026, 1, 26, 11, 0, tzinfo=IST)
    weekend = datetime(2026, 4, 18, 11, 0, tzinfo=IST)
    q = MarketDataRecord("INFY", 1500.0, "KOTAK_NEO_API", good_day, good_day, DataStatus.LIVE)

    # Swing R:R > SWING_MAX_RR (3.0) rejected
    excessive_rr = TradeProposal(
        proposal_id="SWG-RR-5",
        symbol="INFY",
        asset_type=AssetType.EQUITY_SWING,
        side=Side.BUY,
        strategy_name="SWING",
        entry_price=1500.0,
        stop_loss=1480.0,
        target_price=1600.0,  # 5:1 R:R
        proposed_risk=2000.0,
        market_regime=MarketRegime.STRONG_BULLISH,
        reasoning="Too aggressive R:R",
    )
    res_rr = engine.validate_proposal(excessive_rr, q, good_day)
    assert res_rr.approved is False
    assert "exceeds maximum" in res_rr.reason

    # Holiday & weekend rejected even without caller passing is_market_holiday=True
    valid_swing = TradeProposal(
        proposal_id="SWG-HOL",
        symbol="INFY",
        asset_type=AssetType.EQUITY_SWING,
        side=Side.BUY,
        strategy_name="SWING",
        entry_price=1500.0,
        stop_loss=1480.0,
        target_price=1550.0,
        proposed_risk=2000.0,
        market_regime=MarketRegime.STRONG_BULLISH,
        reasoning="Valid RR",
    )
    assert engine.validate_proposal(valid_swing, MarketDataRecord("INFY", 1500.0, "KOTAK_NEO_API", holiday, holiday, DataStatus.LIVE), holiday).approved is False
    assert engine.validate_proposal(valid_swing, MarketDataRecord("INFY", 1500.0, "KOTAK_NEO_API", weekend, weekend, DataStatus.LIVE), weekend).approved is False


def test_indicators_mathematical_identities():
    # Flat closes -> Wilder RSI == 50.0 (not 100.0!)
    assert rsi([100.0] * 20, period=14) == 50.0
    # Monotonic rise -> Wilder RSI == 100.0
    assert rsi([100.0 + i for i in range(25)], period=14) == 100.0

    # Wilder ADX strong steady trend vs chop
    highs_t = [100.0 + i * 2.0 + 1.0 for i in range(40)]
    lows_t = [100.0 + i * 2.0 - 0.5 for i in range(40)]
    closes_t = [100.0 + i * 2.0 + 0.5 for i in range(40)]
    assert adx(highs_t, lows_t, closes_t, period=14) > 35.0

    # Stateful Supertrend on uptrend vs downtrend
    st_up = supertrend(highs_t, lows_t, closes_t, period=10, multiplier=2.5)
    assert st_up["direction"] == "BULLISH"
    highs_d = [200.0 - i * 2.0 + 0.5 for i in range(40)]
    lows_d = [200.0 - i * 2.0 - 1.0 for i in range(40)]
    closes_d = [200.0 - i * 2.0 - 0.5 for i in range(40)]
    st_dn = supertrend(highs_d, lows_d, closes_d, period=10, multiplier=2.5)
    assert st_dn["direction"] == "BEARISH"

    # Session-anchored VWAP ignores yesterday's outlier bars
    ts = [
        "2026-04-14T15:15:00+05:30",
        "2026-04-14T15:20:00+05:30",
        "2026-04-15T09:15:00+05:30",
        "2026-04-15T09:20:00+05:30",
    ]
    v = vwap([500.0, 500.0, 100.0, 102.0], [1_000_000, 1_000_000, 10_000, 10_000], timestamps=ts, now_ist=datetime(2026, 4, 15, 10, 0, tzinfo=IST))
    assert v == pytest.approx(101.0, abs=0.01)


def test_backtest_timeframe_filtering_single_charges_and_non_overlapping_wf():
    base_ts = datetime(2026, 4, 1, 9, 15, tzinfo=IST)
    candles = []
    px = 100.0
    for i in range(180):
        step = 1.2 if (i // 20) % 2 == 0 else -0.6
        o = px
        c = max(10.0, px + step)
        h = max(o, c) + 1.5
        l = max(1.0, min(o, c) - 1.2)
        candles.append({
            "timestamp": (base_ts + timedelta(minutes=15 * i)).isoformat(),
            "interval": "15m",
            "open": round(o, 2),
            "high": round(h, 2),
            "low": round(l, 2),
            "close": round(c, 2),
            "volume": 200_000,
        })
        px = c

    # Inject foreign 1d candles that must be filtered when timeframe="15m"
    mixed = candles[:60] + [
        {"timestamp": "2026-04-02T09:15:00+05:30", "interval": "1d", "open": 900.0, "high": 950.0, "low": 880.0, "close": 940.0, "volume": 500000}
    ] + candles[60:]

    engine = BacktestEngine(initial_capital=100_000.0)
    res_clean = engine.run("RELIANCE", candles, timeframe="15m")
    res_mixed = engine.run("RELIANCE", mixed, timeframe="15m")
    assert res_clean.total_bars == len(candles)
    assert res_mixed.total_bars == len(candles)
    assert res_mixed.total_trades == res_clean.total_trades

    wf = engine.run_walk_forward("RELIANCE", candles, folds=3, warmup_bars=30, timeframe="15m")
    assert wf.folds == 3
    # Non-overlapping: sum of fold bars == total usable bars
    assert sum(f["bars"] for f in wf.fold_results) == len(candles) - 30
