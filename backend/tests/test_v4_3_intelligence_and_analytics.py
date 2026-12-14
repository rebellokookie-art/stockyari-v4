import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.ai.research_agent import build_transparent_trade_explanation
from app.autonomy.orchestrator import AutonomousOrchestrator
from app.intelligence.market_intelligence import MarketIntelligenceEngine
from app.main import app
from app.security import get_api_secret
from app.models.schemas import AssetType, DataStatus, MarketDataRecord, MarketRegime, Side, TradeProposal
from app.portfolio.ledger_store import PersistentLedgerStore

IST = ZoneInfo("Asia/Kolkata")
API_HEADERS = {"X-Stockyari-API-Key": get_api_secret()}


def _make_candles(base: float = 2500.0, count: int = 30, breakout: bool = True):
    now = datetime.now(IST)
    candles = []
    px = base
    for i in range(count):
        ts = (now - timedelta(minutes=(count - i) * 15)).isoformat()
        if i == count - 1 and breakout:
            o = px
            c = round(px * 1.02, 2)
            h = round(c * 1.003, 2)
            l = round(o * 0.998, 2)
            vol = 500000
        else:
            o = round(px, 2)
            c = round(px + 1.5, 2)
            h = round(c + 2.0, 2)
            l = round(o - 2.0, 2)
            vol = 120000
        candles.append({"ts": ts, "open": o, "high": h, "low": l, "close": c, "volume": vol})
        px = c
    return candles


def test_market_intelligence_fii_dii_and_vix():
    eng = MarketIntelligenceEngine()
    now = datetime.now(IST)

    # Unconfigured FII/DII must report UNAVAILABLE honestly
    unavail = eng.analyze_fii_dii(now)
    assert unavail["status"] == "UNAVAILABLE"
    assert unavail["confidence"] == 0

    # Ingested FII/DII produces structured bias & evidence
    live_fii = eng.set_fii_dii_snapshot(fii_net_cr=1450.5, dii_net_cr=320.0, trade_date="2026-12-13")
    assert live_fii["status"] == "LIVE"
    assert live_fii["bias"] == "INSTITUTIONAL_ACCUMULATION"
    assert live_fii["combined_net_cr"] == 1770.5
    assert live_fii["confidence"] > 0

    # VIX analysis
    vix_q = MarketDataRecord("INDIAVIX", 24.5, "KOTAK_NEO", now, now, DataStatus.LIVE)
    vix_res = eng.analyze_india_vix(vix_q, now)
    assert vix_res["regime"] == "HIGH_VOLATILITY_STRESS"
    assert vix_res["is_live"] is True
    assert vix_res["confidence"] >= 80


def test_symbol_microstructure_and_breadth():
    eng = MarketIntelligenceEngine()
    now = datetime.now(IST)
    candles = _make_candles(2500.0, 30, breakout=True)
    ltp = candles[-1]["close"]
    q = MarketDataRecord("RELIANCE", ltp, "KOTAK_NEO", now, now, DataStatus.LIVE, bid=ltp - 0.5, ask=ltp + 0.5, volume=500000)

    micro = eng.analyze_symbol_microstructure("RELIANCE", q, candles, data_status="LIVE", now_ist=now)
    assert micro["status"] == "LIVE"
    assert micro["order_flow"]["depth_available"] is True
    assert micro["volume_analysis"]["rvol"] >= 2.0
    assert micro["volume_analysis"]["unusual_activity"] is True
    assert micro["breakout"]["confirmed"] is True
    assert micro["catalysts"]["status"] == "UNAVAILABLE"

    breadth = eng.analyze_breadth_and_sectors(
        {"RELIANCE": q},
        {"RELIANCE": {"candles": candles, "data_status": "LIVE"}},
        now_ist=now,
    )
    assert breadth["advances"] == 1
    assert breadth["evaluated"] == 1
    assert len(breadth["sectors"]) == 1


def test_trade_detail_timeline_and_portfolio_analytics():
    ledger = PersistentLedgerStore(":memory:")
    orch = AutonomousOrchestrator(ledger)
    now = datetime(2026, 12, 13, 10, 30, tzinfo=IST)
    q = MarketDataRecord("RELIANCE", 2500.0, "KOTAK_NEO", now, now, DataStatus.LIVE)

    expl = build_transparent_trade_explanation(
        {
            "symbol": "RELIANCE",
            "side": "BUY",
            "strategy_name": "ORB",
            "entry_price": 2500.0,
            "stop_loss": 2475.0,
            "target_price": 2550.0,
            "target_2": 2575.0,
            "market_regime": "STRONG_BULLISH",
            "reasoning": "ORB breakout on 2.4x RVOL",
        },
        accepted=True,
        decision_reason="Confirmed 20-bar breakout with RVOL 2.4x",
    )

    prop = TradeProposal(
        proposal_id="V43-TEST-1",
        symbol="RELIANCE",
        asset_type=AssetType.EQUITY_INTRADAY,
        side=Side.BUY,
        strategy_name="ORB",
        entry_price=2500.0,
        stop_loss=2475.0,
        target_price=2550.0,
        target_2=2575.0,
        proposed_risk=1000.0,
        market_regime=MarketRegime.STRONG_BULLISH,
        reasoning="ORB breakout on 2.4x RVOL",
        trade_context={"explanation": expl, "indicators": {"ema_9": 2498.0, "rsi_14": 64.2}},
    )
    res = orch.execute_validated_proposal(prop, q, now, is_holiday=False)
    assert res["approved"] is True
    oid = res["order"]["order_id"]

    # Check open trade detail + 7-stage timeline
    detail_open = orch.get_trade_detail(oid, current_quote=MarketDataRecord("RELIANCE", 2520.0, "KOTAK_NEO", now, now, DataStatus.LIVE))
    assert detail_open is not None
    assert len(detail_open["timeline"]) == 7
    assert [s["stage"] for s in detail_open["timeline"]] == [
        "SCAN", "ANALYSE", "APPROVE", "RISK VALIDATION", "ENTRY", "MONITOR", "EXIT"
    ]
    assert detail_open["unrealized_pnl"] > 0
    assert detail_open["target_2"] == 2575.0

    # Close trade and check portfolio analytics
    closed = orch.close_trade_by_id(oid, 2550.0, reason="TARGET_HIT", now_ist=now + timedelta(minutes=30))
    assert closed is not None

    analytics = orch.get_portfolio_analytics(now_ist=now + timedelta(minutes=35))
    assert analytics["closed_count"] == 1
    assert analytics["win_rate"] == 100.0
    assert analytics["total_pnl"] > 0
    assert analytics["todays_pnl"] > 0
    assert len(analytics["equity_curve"]) == 2
    assert len(analytics["strategy_performance"]) == 1


def test_v4_3_api_routes():
    client = TestClient(app)

    r_intel = client.get("/api/intelligence/overview", headers=API_HEADERS)
    assert r_intel.status_code == 200
    body = r_intel.json()
    assert "regime" in body
    assert "india_vix" in body
    assert "fii_dii" in body
    assert "breadth_and_sectors" in body

    r_sym = client.get("/api/intelligence/symbol/RELIANCE", headers=API_HEADERS)
    assert r_sym.status_code == 200
    assert r_sym.json()["symbol"] == "RELIANCE"

    r_ana = client.get("/api/portfolio/analytics", headers=API_HEADERS)
    assert r_ana.status_code == 200
    assert "equity_curve" in r_ana.json()
    assert "max_drawdown" in r_ana.json()
