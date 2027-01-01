from __future__ import annotations

import math
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.autonomy.specialist_agents import (
    AgentInput,
    AgentReport,
    IndependentRiskAuditorAgent,
    InstitutionalIntelligenceAgent,
    MacroIntelligenceAgent,
    MarketRegimeAgent,
    NewsSentimentAgent,
    OptionsIntelligenceAgent,
    OrderFlowAgent,
    SignalDirection,
    SpecialistStrategySelectionAgent,
    StockYariAIOrchestrator,
    TechnicalAnalysisAgent,
    TradeReviewAgent,
)
from app.strategies.indicators import ema, rsi

IST = ZoneInfo("Asia/Kolkata")
VALID_DIRECTIONS = {m.value for m in SignalDirection}

ALL_AGENTS = [
    ("technical_analysis", TechnicalAnalysisAgent),
    ("options_intelligence", OptionsIntelligenceAgent),
    ("order_flow", OrderFlowAgent),
    ("institutional_intelligence", InstitutionalIntelligenceAgent),
    ("macro_intelligence", MacroIntelligenceAgent),
    ("news_sentiment", NewsSentimentAgent),
    ("market_regime", MarketRegimeAgent),
    ("strategy_selection", SpecialistStrategySelectionAgent),
    ("independent_risk_auditor", IndependentRiskAuditorAgent),
    ("trade_review", TradeReviewAgent),
]

SCENARIOS = [
    "strong_bullish",
    "strong_bearish",
    "sideways",
    "high_volatility",
    "low_volume",
    "sudden_gap_up",
    "sudden_gap_down",
    "stale_market_feed",
    "missing_candles",
    "invalid_ohlcv_nan",
    "conflicting_indicators",
    "extreme_spreads",
    "market_holiday",
    "market_closed",
    "insufficient_historical_data",
    "broker_disconnection",
    "duplicate_signals",
    "risk_limit_breach",
    "emergency_pause",
    "recovery_after_failure",
]


def _make_candles(
    count: int = 40,
    start: float = 2400.0,
    step: float = 4.0,
    vol: int = 200_000,
    base_time: datetime | None = None,
) -> list[dict]:
    t0 = base_time or datetime(2026, 4, 15, 10, 0, tzinfo=IST)
    rows = []
    px = start
    for i in range(count):
        o = px
        c = max(1.0, px + step)
        h = max(o, c) + abs(step) * 0.6 + 2.0
        l = max(0.5, min(o, c) - abs(step) * 0.6 - 2.0)
        rows.append(
            {
                "timestamp": (t0 + timedelta(minutes=5 * i)).isoformat(),
                "open": round(o, 2),
                "high": round(h, 2),
                "low": round(l, 2),
                "close": round(c, 2),
                "volume": vol,
                "delivery_pct": 58.0,
            }
        )
        px = c
    return rows


def _make_indicators(candles: list[dict], ltp: float, supertrend: str = "BULLISH", macd_hist: float = 4.2, rvol: float = 2.1, adx: float = 28.0) -> dict:
    closes = [float(c["close"]) for c in candles if math.isfinite(float(c.get("close", 0)))]
    if not closes:
        return {}
    return {
        "ltp": ltp,
        "ema20": round(ema(closes, 20), 2),
        "ema50": round(ema(closes, 50), 2),
        "rsi14": round(rsi(closes, 14), 2),
        "adx14": adx,
        "vwap": round(ltp * 0.992, 2),
        "supertrend_direction": supertrend,
        "rvol": rvol,
        "macd_hist": macd_hist,
        "data_status": "LIVE",
    }


def _make_option_chain(spot: float, bullish: bool = True, spread_mult: float = 1.0) -> dict:
    strikes = [int(round((spot + offset) / 50.0) * 50) for offset in (-100, -50, 0, 50, 100)]
    ce_oi = [60_000, 90_000, 150_000, 220_000, 280_000] if bullish else [450_000, 380_000, 300_000, 150_000, 90_000]
    pe_oi = [520_000, 460_000, 390_000, 280_000, 195_000] if bullish else [90_000, 110_000, 160_000, 240_000, 320_000]
    rows = []
    for k, coi, poi in zip(strikes, ce_oi, pe_oi):
        ce_ltp = max(12.0, abs(spot - k) * 0.4 + 45.0)
        pe_ltp = max(12.0, abs(k - spot) * 0.4 + 42.0)
        half_sp = 0.75 * spread_mult
        rows.append(
            {
                "strike": k,
                "ce_ltp": ce_ltp,
                "ce_bid": max(0.05, ce_ltp - half_sp),
                "ce_ask": ce_ltp + half_sp,
                "ce_oi": coi,
                "ce_iv": 15.2,
                "pe_ltp": pe_ltp,
                "pe_bid": max(0.05, pe_ltp - half_sp),
                "pe_ask": pe_ltp + half_sp,
                "pe_oi": poi,
                "pe_iv": 16.0,
            }
        )
    return {
        "symbol": "NIFTY",
        "expiry": "2026-04-30",
        "spot": spot,
        "provider": "KOTAK_NEO",
        "data_status": "LIVE",
        "chain": rows,
    }


def _build_scenario_input(scenario: str) -> AgentInput:
    now_ist = datetime(2026, 4, 15, 11, 30, tzinfo=IST)
    candles = _make_candles(55, 2400.0, 3.5, 220_000)
    last_close = candles[-1]["close"]
    quote = {
        "symbol": "RELIANCE",
        "ltp": last_close,
        "bid": last_close - 0.5,
        "ask": last_close + 0.5,
        "bid_qty": 180_000,
        "ask_qty": 95_000,
        "depth_bids": [{"price": last_close - 0.5, "qty": 100_000}, {"price": last_close - 1.0, "qty": 80_000}],
        "depth_asks": [{"price": last_close + 0.5, "qty": 55_000}, {"price": last_close + 1.0, "qty": 40_000}],
        "volume": 950_000,
        "avg_volume": 500_000,
        "change_pct": 1.8,
        "delivery_pct": 62.0,
        "data_status": "LIVE",
        "status": "LIVE",
        "received_timestamp": now_ist.isoformat(),
        "exchange_timestamp": (now_ist - timedelta(seconds=2)).isoformat(),
    }
    indicators = _make_indicators(candles, last_close, supertrend="BULLISH", macd_hist=4.5, rvol=2.2, adx=29.0)
    option_chain = _make_option_chain(last_close, bullish=True)
    fii_dii = {
        "date": "2026-04-15",
        "fii_cash_net": 1850.0,
        "dii_cash_net": 920.0,
        "raw_source": "NSE_OFFICIAL",
    }
    news = [
        {"headline": "Reliance posts record quarterly profit surge and brokerage upgrades", "summary": "Earnings beat expectations across segments", "impact_level": "HIGH", "symbol": "RELIANCE"},
        {"headline": "Reliance expands green energy order book", "summary": "Strong outlook boosted shares", "impact_level": "MEDIUM", "symbol": "RELIANCE"},
    ]
    macro = {
        "india_vix": 13.8,
        "nifty_change_pct": 0.9,
        "advance_decline_ratio": 1.9,
        "nifty_above_20ema": True,
        "adx14": 29.0,
        "rvol": 2.2,
        "data_status": "LIVE",
    }
    proposal = {
        "symbol": "RELIANCE",
        "asset_type": "EQUITY_INTRADAY",
        "direction": "BUY",
        "entry": last_close,
        "stop_loss": round(last_close - 22.0, 2),
        "target": round(last_close + 48.0, 2),
        "proposed_risk": 1500.0,
        "confidence": 76.0,
        "strategy": "MOMENTUM_BREAKOUT",
    }
    risk_state = {
        "remaining_intraday_options_risk": 2400.0,
        "daily_loss_locked": False,
        "consecutive_losses": 0,
        "emergency_stop_active": False,
    }
    closed_trade = {
        "order_id": "PAPER-REV-1",
        "symbol": "RELIANCE",
        "side": "BUY",
        "entry_price": 2420.0,
        "exit_price": 2475.0,
        "qty": 10,
        "gross_pnl": 580.0,
        "charges": 30.0,
        "net_pnl": 550.0,
        "strategy_name": "MOMENTUM_BREAKOUT",
        "rvol": 2.1,
        "trade_context": {"regime": "TRENDING_UP"},
    }

    if scenario == "strong_bullish":
        pass
    elif scenario == "strong_bearish":
        candles = _make_candles(55, 2600.0, -3.5, 260_000)
        last_close = candles[-1]["close"]
        quote.update({
            "ltp": last_close, "bid": last_close - 0.5, "ask": last_close + 0.5,
            "change_pct": -2.4, "bid_qty": 75_000, "ask_qty": 210_000,
            "depth_bids": [{"price": last_close - 0.5, "qty": 75_000}],
            "depth_asks": [{"price": last_close + 0.5, "qty": 210_000}],
        })
        indicators = _make_indicators(candles, last_close, supertrend="BEARISH", macd_hist=-4.5, rvol=2.3, adx=31.0)
        indicators["vwap"] = round(last_close * 1.008, 2)
        option_chain = _make_option_chain(last_close, bullish=False)
        fii_dii.update({"fii_cash_net": -2400.0, "dii_cash_net": -300.0})
        news = [{"headline": "Reliance misses quarterly margin estimates, downgrades and loss warning follow", "summary": "Weak demand outlook", "impact_level": "HIGH", "symbol": "RELIANCE"}]
        macro.update({"india_vix": 18.5, "nifty_change_pct": -1.6, "advance_decline_ratio": 0.45, "nifty_above_20ema": False})
        proposal.update({"direction": "SELL", "entry": last_close, "stop_loss": last_close + 25.0, "target": last_close - 52.0})
        closed_trade.update({"gross_pnl": -370.0, "charges": 30.0, "net_pnl": -400.0})
    elif scenario == "sideways":
        candles = _make_candles(55, 2500.0, 0.1, 110_000)
        last_close = candles[-1]["close"]
        quote.update({
            "ltp": last_close, "bid": last_close - 0.3, "ask": last_close + 0.3,
            "change_pct": 0.05, "bid_qty": 100_000, "ask_qty": 102_000,
            "depth_bids": [{"price": last_close - 0.3, "qty": 100_000}],
            "depth_asks": [{"price": last_close + 0.3, "qty": 102_000}],
        })
        indicators = {"ltp": last_close, "ema20": 2501.0, "ema50": 2500.8, "rsi14": 50.2, "adx14": 11.5, "vwap": 2501.2, "supertrend_direction": "NEUTRAL", "rvol": 1.0, "macd_hist": 0.05, "data_status": "LIVE"}
        news = [{"headline": "Reliance trades flat ahead of sector update", "summary": "Quiet session", "impact_level": "LOW", "symbol": "RELIANCE"}]
        macro.update({"india_vix": 12.1, "nifty_change_pct": 0.02, "adx14": 11.5, "advance_decline_ratio": 1.0})
    elif scenario == "high_volatility":
        candles = _make_candles(55, 2500.0, 12.0, 420_000)
        last_close = candles[-1]["close"]
        quote.update({"ltp": last_close, "bid": last_close - 4.0, "ask": last_close + 4.0, "change_pct": 4.2})
        indicators = _make_indicators(candles, last_close, supertrend="BULLISH", macd_hist=8.0, rvol=3.5, adx=42.0)
        macro.update({"india_vix": 34.5, "nifty_change_pct": -2.1})
    elif scenario == "low_volume":
        candles = _make_candles(55, 2450.0, 1.5, 4_000)
        quote.update({"volume": 12_000, "avg_volume": 500_000, "delivery_pct": 18.0, "bid_qty": 2_000, "ask_qty": 2_100})
        indicators["rvol"] = 0.35
    elif scenario == "sudden_gap_up":
        candles = _make_candles(54, 2400.0, 0.5, 180_000) + [
            {"timestamp": (now_ist - timedelta(minutes=5)).isoformat(), "open": 2530.0, "high": 2555.0, "low": 2520.0, "close": 2548.0, "volume": 900_000}
        ]
        last_close = 2548.0
        quote.update({"ltp": last_close, "bid": last_close - 1.0, "ask": last_close + 1.0, "change_pct": 5.3})
        indicators = _make_indicators(candles, last_close)
    elif scenario == "sudden_gap_down":
        candles = _make_candles(54, 2500.0, -0.5, 180_000) + [
            {"timestamp": (now_ist - timedelta(minutes=5)).isoformat(), "open": 2360.0, "high": 2372.0, "low": 2340.0, "close": 2345.0, "volume": 980_000}
        ]
        last_close = 2345.0
        quote.update({"ltp": last_close, "bid": last_close - 1.0, "ask": last_close + 1.0, "change_pct": -5.6})
        indicators = _make_indicators(candles, last_close, supertrend="BEARISH", macd_hist=-5.0)
    elif scenario == "stale_market_feed":
        stale_ts = (now_ist - timedelta(minutes=25)).isoformat()
        quote.update({"data_status": "CACHED", "status": "CACHED", "received_timestamp": stale_ts, "exchange_timestamp": stale_ts})
        indicators["data_status"] = "CACHED"
        option_chain["data_status"] = "CACHED"
        macro["data_status"] = "CACHED"
        fii_dii["date"] = "2020-01-01"
    elif scenario == "missing_candles":
        candles = []
        indicators = {}
    elif scenario == "invalid_ohlcv_nan":
        candles = [{"timestamp": now_ist.isoformat(), "open": float("nan"), "high": 100.0, "low": 120.0, "close": float("inf"), "volume": -10}]
        quote.update({"ltp": float("nan"), "bid": float("nan"), "ask": float("nan"), "volume": float("nan"), "bid_qty": float("nan"), "ask_qty": float("nan")})
        indicators = {"ltp": float("nan"), "rsi14": float("nan"), "ema20": float("inf"), "ema50": float("nan"), "adx14": float("nan"), "vwap": float("nan")}
        macro.update({"india_vix": float("nan"), "nifty_change_pct": float("nan")})
        fii_dii.update({"fii_cash_net": float("nan"), "dii_cash_net": float("nan")})
        proposal.update({"proposed_risk": float("nan"), "entry": float("nan")})
        closed_trade.update({"net_pnl": float("nan"), "gross_pnl": float("nan"), "charges": float("nan")})
    elif scenario == "conflicting_indicators":
        indicators.update({"ema20": 2550.0, "ema50": 2510.0, "rsi14": 28.0, "vwap": 2610.0, "adx14": 14.0, "supertrend_direction": "BEARISH", "macd_hist": -1.5})
        quote.update({"bid_qty": 60_000, "ask_qty": 180_000, "change_pct": 1.1})
        fii_dii.update({"fii_cash_net": -1800.0, "dii_cash_net": 1950.0})
        news = [
            {"headline": "Reliance posts record profit surge", "summary": "Strong revenue", "impact_level": "HIGH", "symbol": "RELIANCE"},
            {"headline": "Reliance faces heavy regulatory penalty and weak margin guidance", "summary": "Downgrade warning", "impact_level": "HIGH", "symbol": "RELIANCE"},
        ]
    elif scenario == "extreme_spreads":
        quote.update({
            "ltp": 2500.0, "bid": 2440.0, "ask": 2560.0,
            "depth_bids": [{"price": 2440.0, "qty": 50_000}],
            "depth_asks": [{"price": 2560.0, "qty": 50_000}],
        })
        option_chain = _make_option_chain(2500.0, bullish=True, spread_mult=40.0)
    elif scenario == "market_holiday":
        now_ist = datetime(2026, 1, 26, 11, 0, tzinfo=IST)
        quote.update({"data_status": "CACHED", "status": "CACHED", "received_timestamp": now_ist.isoformat()})
        macro["market_session"] = "HOLIDAY"
    elif scenario == "market_closed":
        now_ist = datetime(2026, 4, 15, 19, 30, tzinfo=IST)
        quote.update({"data_status": "CACHED", "status": "CACHED", "received_timestamp": now_ist.isoformat()})
        macro["market_session"] = "CLOSED"
    elif scenario == "insufficient_historical_data":
        candles = _make_candles(3, 2480.0, 2.0, 150_000)
        indicators = {"ltp": 2486.0, "rsi14": 55.0}
    elif scenario == "broker_disconnection":
        quote = None
        candles = []
        indicators = {}
        option_chain = None
        fii_dii = None
        news = []
        macro = {"data_status": "UNAVAILABLE"}
    elif scenario == "duplicate_signals":
        proposal["duplicate_signal"] = True
    elif scenario == "risk_limit_breach":
        risk_state.update({"remaining_intraday_options_risk": 0.0, "daily_loss_locked": True, "consecutive_losses": 3})
        proposal.update({"proposed_risk": 2500.0})
    elif scenario == "emergency_pause":
        risk_state["emergency_stop_active"] = True
        macro["emergency_stop_active"] = True
    elif scenario == "recovery_after_failure":
        pass

    return AgentInput(
        symbol="RELIANCE",
        timeframe="15m",
        quote=quote,
        candles=candles,
        indicators=indicators,
        option_chain=option_chain,
        fii_dii=fii_dii,
        news=news,
        macro=macro,
        proposal=proposal,
        risk_state=risk_state,
        closed_trade=closed_trade,
        now_ist=now_ist,
    )


@pytest.mark.parametrize("agent_key,agent_cls", ALL_AGENTS)
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_agent_20_scenarios(agent_key: str, agent_cls, scenario: str):
    agent = agent_cls()
    if scenario == "recovery_after_failure":
        bad_report = agent.analyze(_build_scenario_input("broker_disconnection"))
        assert isinstance(bad_report, AgentReport)
        inp = _build_scenario_input("strong_bullish")
    else:
        inp = _build_scenario_input(scenario)

    report = agent.analyze(inp)
    assert isinstance(report, AgentReport)
    assert report.agent_id
    assert report.agent_name
    dir_val = report.direction.value if hasattr(report.direction, "value") else str(report.direction)
    assert dir_val in VALID_DIRECTIONS
    assert math.isfinite(report.confidence)
    assert 0.0 <= report.confidence <= 100.0
    assert report.timestamp

    for k, v in (report.metrics or {}).items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            assert math.isfinite(float(v)), f"{agent_key}/{scenario} produced non-finite metric {k}={v}"

    if scenario == "strong_bullish":
        if agent_key in ("technical_analysis", "options_intelligence", "order_flow", "institutional_intelligence", "news_sentiment", "market_regime"):
            assert report.direction == SignalDirection.BULLISH
        elif agent_key == "independent_risk_auditor":
            assert report.metrics.get("approved") is True
        elif agent_key == "trade_review":
            assert report.direction == SignalDirection.NEUTRAL
            assert report.metrics.get("net_pnl") == 550.0

    if scenario == "strong_bearish":
        if agent_key in ("technical_analysis", "options_intelligence", "order_flow", "institutional_intelligence", "news_sentiment"):
            assert report.direction == SignalDirection.BEARISH
        elif agent_key == "trade_review":
            assert report.direction == SignalDirection.NEUTRAL
            assert report.metrics.get("net_pnl") == -400.0

    if scenario == "duplicate_signals":
        second = agent.analyze(_build_scenario_input("duplicate_signals"))
        assert second.direction == report.direction
        assert second.agent_id == report.agent_id

    if scenario in ("emergency_pause", "risk_limit_breach") and agent_key == "independent_risk_auditor":
        assert report.direction == SignalDirection.WAIT
        assert report.metrics.get("approved") is False

    if scenario == "extreme_spreads" and agent_key == "order_flow":
        assert report.direction in {SignalDirection.WAIT, SignalDirection.NEUTRAL}

    if scenario == "stale_market_feed" and agent_key == "institutional_intelligence":
        assert report.data_status in {"STALE", "UNAVAILABLE", "CACHED", "DELAYED"}


def test_orchestrator_timeout_does_not_block_or_crash_other_agents():
    orch = StockYariAIOrchestrator()
    slow_agent = orch.agents[0]
    slow_agent.timeout_sec = 0.15

    def _hang(inp):
        time.sleep(1.2)
        return AgentReport(
            agent_id="technical_analysis",
            agent_name="Technical Analysis Agent",
            responsibility="Slow test",
            timestamp="",
            direction=SignalDirection.BULLISH,
            confidence=90.0,
            confidence_methodology="test",
            data_sources=[],
            data_status="LIVE",
            supporting_evidence=[],
            contradicting_evidence=[],
            risk_observations=[],
            metrics={},
        )

    slow_agent.analyze = _hang  # type: ignore[method-assign]
    t0 = time.monotonic()
    res = orch.evaluate(_build_scenario_input("strong_bullish"))
    elapsed = time.monotonic() - t0
    assert elapsed < 0.85, f"Orchestrator hung on Pool shutdown: took {elapsed:.2f}s"
    assert len(res["reports"]) == 10
    assert slow_agent.agent_id in res["failed_agents"]
    timed_out = [r for r in res["reports"] if r["agent_id"] == slow_agent.agent_id][0]
    assert timed_out["status"] == "TIMEOUT"
    healthy = [r for r in res["reports"] if r["agent_id"] != slow_agent.agent_id]
    assert all(r["status"] in {"OK", "PARTIAL", "NO_TRADE"} for r in healthy)


def test_orchestrator_exception_in_one_agent_isolated_and_stats_tracked():
    orch = StockYariAIOrchestrator()
    broken = orch.agents[5]  # NewsSentimentAgent

    def _boom(inp):
        raise RuntimeError("synthetic failure")

    broken.analyze = _boom  # type: ignore[method-assign]
    res = orch.evaluate(_build_scenario_input("strong_bullish"))
    assert len(res["reports"]) == 10
    news_row = [r for r in res["reports"] if r["agent_id"] == broken.agent_id][0]
    assert news_row["status"] == "ERROR"
    assert broken.agent_id in res["failed_agents"]
    assert res["agent_stats"][broken.agent_id]["errors"] >= 1
