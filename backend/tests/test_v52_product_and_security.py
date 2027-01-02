from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

import app.main as api
from app.alerts.telegram import TelegramNotifier
from app.portfolio.ledger_store import PersistentLedgerStore

IST = ZoneInfo("Asia/Kolkata")
HEADERS = {"X-Stockyari-API-Key": api.os.getenv("STOCKYARI_API_KEY", "stockyari-v3-dev-key")}


def test_security_headers_and_paper_only_header_present():
    client = TestClient(api.app)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.headers.get("x-content-type-options") == "nosniff"
    assert resp.headers.get("x-frame-options") == "DENY"
    assert resp.headers.get("referrer-policy") == "no-referrer"
    assert resp.headers.get("x-execution-mode") == "PAPER_ONLY"


def test_sensitive_endpoint_rate_limiting_returns_429(monkeypatch):
    monkeypatch.setattr(api, "_RATE_MAX_CALLS", 3)
    with api._RATE_LOCK:
        api._RATE_BUCKETS.clear()

    client = TestClient(api.app, headers=HEADERS)
    for _ in range(3):
        r = client.post("/api/settings", json={"key": "demo_setting_probe", "value": "1"})
        assert r.status_code in (200, 400, 422)
    limited = client.post("/api/settings", json={"key": "demo_setting_probe", "value": "1"})
    assert limited.status_code == 429
    with api._RATE_LOCK:
        api._RATE_BUCKETS.clear()


def test_telegram_trade_with_lukas_branding_and_worker_failure_alert():
    mock_http = MagicMock()
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_http.post.return_value = mock_resp

    tg = TelegramNotifier(bot_token="123456:TEST_TOKEN_SECRET", chat_id="-1001234", enabled=True, http_client=mock_http)
    assert tg.send_trade_open({
        "order_id": "PAPER-TWL-1",
        "symbol": "RELIANCE",
        "side": "BUY",
        "status": "OPEN",
        "entry_price": 2500.0,
        "stop_loss": 2475.0,
        "target_price": 2550.0,
        "quantity": 10,
        "strategy_name": "ORB",
    }) is True
    sent_open = mock_http.post.call_args.kwargs["json"]["text"]
    assert "Trade with Lukas" in sent_open
    assert "PAPER TRADE" in sent_open

    assert tg.send_worker_failure("stockyari-worker", "Simulated timeout bot123456:TEST_TOKEN_SECRET", "2026-04-15") is True
    sent_fail = mock_http.post.call_args.kwargs["json"]["text"]
    assert "Trade with Lukas" in sent_fail
    assert "WORKER FAILURE ALERT" in sent_fail
    assert "123456:TEST_TOKEN_SECRET" not in sent_fail


def test_recovery_preserves_open_positions_and_trade_history_across_restarts(tmp_path):
    db = str(tmp_path / "recovery.db")
    ledger1 = PersistentLedgerStore(db)
    ledger1.save_trade({
        "order_id": "PAPER-REC-1",
        "proposal_id": "PROP-REC-1",
        "symbol": "TCS",
        "asset_type": "EQUITY_INTRADAY",
        "side": "BUY",
        "strategy_name": "MOMENTUM",
        "quantity": 5,
        "entry_price": 3800.0,
        "stop_loss": 3760.0,
        "target_price": 3880.0,
        "allocated_risk": 200.0,
        "status": "OPEN",
        "opened_at": datetime(2026, 4, 15, 10, 0, tzinfo=IST).isoformat(),
    })

    # Simulate process crash/restart on same DB path
    ledger2 = PersistentLedgerStore(db)
    open_trades = ledger2.get_open_trades()
    assert len(open_trades) == 1
    assert open_trades[0]["order_id"] == "PAPER-REC-1"
    assert ledger2.check_health() is True
