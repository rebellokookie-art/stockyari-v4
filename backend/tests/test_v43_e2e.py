import os
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.ai.research_agent import build_transparent_trade_explanation
from app.data.kotak_neo_provider import KotakNeoMarketDataProvider
from app.intelligence.fii_dii_collector import FiiDiiCollector
from app.intelligence.market_intelligence import MarketIntelligenceEngine
from app.intelligence.news_service import MarketNewsService
from app.main import app
from app.models.schemas import DataStatus, MarketDataRecord
from app.portfolio.ledger_store import PersistentLedgerStore

IST = ZoneInfo("Asia/Kolkata")
from app.security import get_api_secret
API_HEADERS = {"X-Stockyari-API-Key": get_api_secret()}


def test_01_fii_dii_collection_dedup_and_api():
    ledger = PersistentLedgerStore(":memory:")
    intel = MarketIntelligenceEngine()

    mock_client = MagicMock()
    mock_home_resp = MagicMock()
    mock_home_resp.raise_for_status = MagicMock()
    mock_api_resp = MagicMock()
    mock_api_resp.raise_for_status = MagicMock()
    mock_api_resp.json.return_value = [
        {"category": "FII/FPI", "date": "12-Dec-2026", "netValue": "-1250.45"},
        {"category": "DII", "date": "12-Dec-2026", "netValue": "1840.20"},
    ]
    mock_client.get.side_effect = [mock_home_resp, mock_api_resp, mock_home_resp, mock_api_resp]

    collector = FiiDiiCollector(http_client=mock_client, max_retries=1)
    res1 = collector.collect_and_store(ledger, intelligence=intel)
    res2 = collector.collect_and_store(ledger, intelligence=intel)  # duplicate date should upsert

    assert res1["ok"] is True
    assert res2["ok"] is True
    hist = ledger.get_fii_dii_history(days=30)
    assert len(hist) == 1
    assert hist[0]["date"] == "2026-12-12"
    assert hist[0]["fii_cash_net"] == -1250.45
    assert hist[0]["dii_cash_net"] == 1840.20
    assert hist[0]["total_net"] == 589.75

    # Graceful fallback on NSE failure
    fail_client = MagicMock()
    fail_client.get.side_effect = RuntimeError("NSE timeout")
    fail_collector = FiiDiiCollector(http_client=fail_client, max_retries=1)
    fail_res = fail_collector.collect_and_store(ledger)
    assert fail_res["ok"] is False
    assert fail_res["status"] == "UNAVAILABLE"

    client = TestClient(app)
    r = client.get("/api/market/fii-dii?days=30", headers=API_HEADERS)
    assert r.status_code == 200
    body = r.json()
    assert "summary_7d" in body and "summary_30d" in body and "history" in body


def test_02_market_news_dedup_and_api():
    ledger = PersistentLedgerStore(":memory:")
    intel = MarketIntelligenceEngine()

    mock_client = MagicMock()
    mock_home = MagicMock()
    mock_api = MagicMock()
    mock_api.json.return_value = [
        {
            "seq_id": "99001",
            "symbol": "RELIANCE",
            "desc": "Financial Results for Q3 FY26 approved by Board",
            "attchmntText": "Strong refining and digital EBITDA growth",
            "an_dt": "2026-12-13 10:15:00",
        },
        {
            "seq_id": "99002",
            "symbol": "TCS",
            "desc": "Company bags major multi-year order win in Europe",
            "attchmntText": "Order value USD 500M",
            "an_dt": "2026-12-13 11:00:00",
        },
    ]
    mock_client.get.side_effect = [mock_home, mock_api, mock_home, mock_api]

    svc = MarketNewsService(http_client=mock_client)
    p1 = svc.poll_and_store(ledger, intelligence=intel, tracked_symbols={"RELIANCE", "TCS"})
    p2 = svc.poll_and_store(ledger, intelligence=intel, tracked_symbols={"RELIANCE", "TCS"})

    assert p1["ok"] is True and p1["inserted"] == 2
    assert p2["ok"] is True and p2["inserted"] == 0  # deduplicated

    rel_news = ledger.get_market_news(symbol="RELIANCE")
    assert len(rel_news) == 1
    assert rel_news[0]["category"] == "EARNINGS"
    assert rel_news[0]["impact_level"] == "HIGH"

    client = TestClient(app)
    r = client.get("/api/market/news?symbol=RELIANCE", headers=API_HEADERS)
    assert r.status_code == 200
    assert "items" in r.json()


def test_03_level2_order_flow_and_kotak_depth():
    class DepthFakeNeo:
        def totp_login(self, **kw): return {"status": "ok"}
        def totp_validate(self, **kw): return {"status": "ok"}
        def quotes(self, instrument_tokens=None, quote_type="all"):
            return {
                "data": [
                    {
                        "ltp": 1455.0,
                        "volume": 120000,
                        "depth": {
                            "buy": [{"price": 1454.5, "qty": 500}, {"price": 1454.0, "qty": 700}],
                            "sell": [{"price": 1455.5, "qty": 200}, {"price": 1456.0, "qty": 250}],
                        },
                    }
                ]
            }

    kotak = KotakNeoMarketDataProvider(consumer_key="k", client_factory=lambda **kw: DepthFakeNeo())
    kotak.login_totp(totp="123456", mobile_number="9999999999", ucc="UCC1", mpin="1234")
    q = kotak.get_quote("RELIANCE")
    assert q.bid_qty == 1200
    assert q.ask_qty == 450
    assert len(q.depth_bids) == 2

    candles = [
        {"open": 1440 + i, "high": 1442 + i, "low": 1439 + i, "close": 1441 + i, "volume": 10000}
        for i in range(25)
    ]
    candles[-1]["volume"] = 25000  # 2.5x RVOL spike

    intel = MarketIntelligenceEngine()
    micro = intel.analyze_symbol_microstructure("RELIANCE", q, candles, data_status="LIVE", now_ist=datetime.now(IST))
    of = micro["order_flow"]
    assert of["bid_ask_imbalance_ratio"] == round(1200 / 450, 2)
    assert of["vwap_deviation_pct"] is not None
    assert of["cumulative_delta"] is not None
    assert micro["volume_analysis"]["rvol"] >= 2.0


def test_04_sector_breadth_and_regime():
    intel = MarketIntelligenceEngine()
    now = datetime.now(IST)
    quotes = {
        "NIFTY": MarketDataRecord("NIFTY", 24500.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE),
        "INDIAVIX": MarketDataRecord("INDIAVIX", 14.2, "KOTAK_NEO_API", now, now, DataStatus.LIVE),
        "NIFTY BANK": MarketDataRecord("NIFTY BANK", 52100.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE),
        "NIFTY IT": MarketDataRecord("NIFTY IT", 43200.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE),
        "RELIANCE": MarketDataRecord("RELIANCE", 1450.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE),
        "TCS": MarketDataRecord("TCS", 4120.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE),
    }
    up_candles = [{"open": 100 + i, "high": 102 + i, "low": 99 + i, "close": 101 + i, "volume": 1000} for i in range(55)]
    candles_map = {
        "NIFTY BANK": {"candles": [{"open": 51500, "close": 52100}, {"open": 52000, "close": 52100}]},
        "NIFTY IT": {"candles": [{"open": 42800, "close": 43200}, {"open": 43100, "close": 43200}]},
        "RELIANCE": {"candles": up_candles},
        "TCS": {"candles": [{"open": 4000, "close": 4120} for _ in range(55)]},
    }
    breadth = intel.analyze_breadth_and_sectors(quotes, candles_map, now)
    assert "pct_above_ema20" in breadth
    assert "pct_above_ema50" in breadth
    assert breadth["market_regime"] in ("TRENDING_BULLISH", "TRENDING_BEARISH", "RANGE_BOUND", "HIGH_VOLATILITY")
    assert len(breadth["sector_indices"]) == 2


def test_05_ai_7_point_trade_explanation():
    expl = build_transparent_trade_explanation(
        setup_summary={
            "symbol": "RELIANCE",
            "side": "BUY",
            "entry_price": 1450.0,
            "stop_loss": 1435.0,
            "target_price": 1480.0,
            "target_2": 1495.0,
            "allocated_risk": 1500.0,
            "strategy_name": "INTRADAY_ORB_VWAP",
            "market_regime": "TRENDING_BULLISH",
            "confidence_score": 84,
        },
        intelligence={
            "symbol_microstructure": {
                "price_change_pct": 1.25,
                "indicators": {"ema_9": 1446.0, "ema_20": 1441.0, "ema_21": 1440.0, "ema_50": 1430.0, "rsi_14": 63.0, "vwap": 1444.0, "vwap_deviation_pct": 0.42},
                "volume_analysis": {"rvol": 2.1, "z_score": 2.4, "confirmation": "CONFIRMED_EXPANSION"},
                "order_flow": {"pressure": "AGGRESSIVE_BUYING", "candle_clv": 0.78, "bid_ask_imbalance_ratio": 2.1, "vwap_deviation_pct": 0.42, "cumulative_delta": 14500.0},
                "breakout": {"state": "CONFIRMED_BREAKOUT"},
                "catalysts": {"items": [{"category": "EARNINGS", "headline": "Strong Q3 results"}]},
            },
            "india_vix": {"vix": 14.1, "regime": "NORMAL_BALANCED", "impact": "Normal volatility"},
            "fii_dii": {"status": "LIVE", "bias": "INSTITUTIONAL_ACCUMULATION", "summary": "FII +800 Cr"},
            "breadth_and_sectors": {"ad_ratio": 2.0, "sectors": [{"sector": "NIFTY ENERGY"}]},
        },
    )
    assert "why_selected" in expl and "EARNINGS" in expl["why_selected"]
    assert expl["entry_sl_targets"]["entry"] == 1450.0
    assert expl["risk_reward_and_check"]["within_2400_warning"] is True
    assert expl["risk_reward_and_check"]["within_3000_cap"] is True
    assert expl["technical_evidence"]["ema_50"] == 1430.0
    assert expl["volume_order_flow_evidence"]["bid_ask_imbalance_ratio"] == 2.1
    assert expl["confidence_score"] == 84


def test_06_and_07_broker_and_system_health_endpoints():
    client = TestClient(app)

    r_brokers = client.get("/api/health/brokers", headers=API_HEADERS)
    assert r_brokers.status_code == 200
    b = r_brokers.json()
    assert b["paper_only"] is True
    assert b["execution_mode"] == "PAPER_ONLY"
    assert b["live_order_endpoints_blocked"] is True
    assert b["kotak_neo"]["role"] == "PRIMARY"
    assert b["upstox"]["role"] == "FALLBACK"

    r_sys = client.get("/api/health/system", headers=API_HEADERS)
    assert r_sys.status_code == 200
    s = r_sys.json()
    assert s["paper_only"] is True
    assert s["timezone"] == "Asia/Kolkata"
    assert s["database"]["ok"] is True
    assert s["risk_limits"]["combined_daily_intraday_options_limit"] == 3000.0
    assert s["risk_limits"]["daily_warning_threshold"] == 2400.0
    assert s["risk_limits"]["swing_risk_limit"] == 3000.0


def test_08_mobile_ui_contract_and_no_overflow():
    root = Path(__file__).resolve().parents[2]
    dist_html = root / "frontend" / "dist" / "index.html"
    css_file = root / "frontend" / "src" / "index.css"
    assert dist_html.exists(), "frontend/dist/index.html must be built"
    html_text = dist_html.read_text(encoding="utf-8")
    assert "viewport" in html_text
    css_text = css_file.read_text(encoding="utf-8")
    assert "overflow-x: hidden" in css_text
    assert "min-height: 44px" in css_text
    assert ".sector-heatmap" in css_text
