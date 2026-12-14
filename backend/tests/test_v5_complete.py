import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

os.environ.setdefault("STOCKYARI_ENV", "development")

from app.config import RISK_POLICY
from app.main import app, _failover, _ledger, _orchestrator
from app.models.schemas import DataStatus, MarketDataRecord
from app.security import get_api_secret
from app.worker import run_single_worker_tick

IST = ZoneInfo("Asia/Kolkata")


def _headers():
    return {"X-Stockyari-API-Key": get_api_secret()}


def test_agents_dashboard_endpoint_returns_all_10_agents():
    client = TestClient(app)
    resp = client.get("/api/agents/dashboard", headers=_headers())
    assert resp.status_code == 200
    data = resp.json()
    assert data["paper_only"] is True
    assert data["total_agents"] == 10
    assert len(data["agents"]) == 10
    expected_ids = {
        "technical_analysis",
        "options_intelligence",
        "order_flow",
        "institutional_intelligence",
        "macro_intelligence",
        "news_sentiment",
        "market_regime",
        "strategy_selection",
        "independent_risk_auditor",
        "trade_review",
    }
    assert {a["agent_id"] for a in data["agents"]} == expected_ids
    for ag in data["agents"]:
        for key in (
            "status",
            "last_heartbeat",
            "current_strategy",
            "current_market_regime",
            "latest_signals",
            "rejected_trades",
            "active_positions_count",
            "realized_pnl",
            "unrealized_pnl",
            "win_rate",
            "error_logs",
        ):
            assert key in ag


def test_worker_persists_agents_dashboard_and_health_diagnostics(monkeypatch):
    now = datetime(2026, 12, 14, 10, 30, tzinfo=IST)

    def fake_quotes(symbols, allow_demo_preview=False, batch_size=50):
        return {
            s: MarketDataRecord(
                symbol=s,
                ltp=24500.0 if s == "NIFTY" else (52000.0 if s == "BANKNIFTY" else (14.2 if s == "INDIAVIX" else 2850.0)),
                status=DataStatus.LIVE,
                source="MOCK_LIVE",
                exchange_timestamp=now,
                received_timestamp=now,
                volume=150000,
                bid=2849.5,
                ask=2850.5,
                bid_qty=500,
                ask_qty=500,
            )
            for s in symbols
        }

    monkeypatch.setattr(_failover, "get_quotes_batch", fake_quotes)
    monkeypatch.setattr(_failover, "get_historical_candles", lambda *a, **kw: {"data_status": "UNAVAILABLE", "candles": []})
    monkeypatch.setattr(_failover, "get_option_chain", lambda *a, **kw: {"data_status": "UNAVAILABLE", "chain": []})

    summary = run_single_worker_tick(_orchestrator, _failover, now_ist=now)
    assert summary["total_agents"] == 10
    assert "last_market_data_update" in summary

    snap = _ledger.load_state("agents_dashboard_snapshot")
    assert isinstance(snap, dict) and len(snap.get("agents", [])) == 10

    client = TestClient(app)
    h = client.get("/api/health").json()
    assert h["paper_only"] is True
    assert h["db_healthy"] is True
    assert h["agent_health"]["total_agents"] == 10
    assert h["worker_heartbeat"] is not None


def test_option_chain_returns_expiries_and_payoff_curve(monkeypatch):
    mock_chain = {
        "symbol": "NIFTY",
        "expiry": "2026-12-17",
        "spot": 24500.0,
        "lot_size": 75,
        "data_status": "LIVE",
        "chain": [
            {"strike": 24450, "expiry": "2026-12-17", "ce_oi": 1200000, "pe_oi": 1500000, "ce_vol": 50000, "pe_vol": 60000, "ce_ltp": 185.0, "pe_ltp": 92.0, "ce_iv": 13.5, "pe_iv": 14.1, "lot_size": 75},
            {"strike": 24500, "expiry": "2026-12-17", "ce_oi": 1800000, "pe_oi": 1750000, "ce_vol": 80000, "pe_vol": 75000, "ce_ltp": 145.0, "pe_ltp": 120.0, "ce_iv": 13.2, "pe_iv": 13.8, "lot_size": 75, "is_atm": True},
            {"strike": 24550, "expiry": "2026-12-17", "ce_oi": 2100000, "pe_oi": 1100000, "ce_vol": 70000, "pe_vol": 40000, "ce_ltp": 110.0, "pe_ltp": 152.0, "ce_iv": 13.0, "pe_iv": 13.5, "lot_size": 75},
        ],
    }
    monkeypatch.setattr(_failover, "get_option_chain", lambda sym, expiry=None: mock_chain)
    client = TestClient(app)
    resp = client.get("/api/market/option-chain/NIFTY", headers=_headers())
    assert resp.status_code == 200
    body = resp.json()
    assert body["expiries"] == ["2026-12-17"]
    assert body["spot"] == 24500.0
    assert len(body["payoff_curve"]) >= 5
    assert "delta" in body["atm_ce_greeks"]
    assert "gamma" in body["atm_ce_greeks"]


def test_immutable_paper_only_and_risk_limits():
    assert RISK_POLICY.EXECUTION_MODE == "PAPER_ONLY"
    assert RISK_POLICY.COMBINED_INTRADAY_OPTIONS_DAILY_RISK == 3000.0
    assert RISK_POLICY.DAILY_LOSS_WARNING_THRESHOLD == 2400.0
    assert RISK_POLICY.SWING_MAX_RISK_PER_TRADE == 3000.0
