"""The API as the Android app uses it, with a separate worker sharing only the database."""
import os
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import app.main as api
from app.autonomy.independent_agents import IndependentAgentManager
from app.data import failover_manager
from app.worker import run_single_worker_tick
from tests.market_sim import SimulatedMarket, build_stack, listing

HEADERS = {"X-Stockyari-API-Key": os.getenv("STOCKYARI_API_KEY", "stockyari-v3-dev-key")}
SYMBOLS = [f"STOCK{i:03d}" for i in range(90)]
APP_TIMEOUT = 10  # seconds before the app gives up on a request


@pytest.fixture
def market(monkeypatch):
    sim = SimulatedMarket(SYMBOLS)
    sim.pin_clock(monkeypatch)
    monkeypatch.setattr(failover_manager, "time", SimpleNamespace(monotonic=lambda: sim.now.timestamp()))
    history = sim.historical_data

    def paced(**kwargs):
        sim.now += timedelta(seconds=1)
        return history(**kwargs)

    sim.historical_data = paced
    return sim


@pytest.fixture
def web(market, monkeypatch, tmp_path):
    """The API process: its own orchestrator and broker client on the shared database file."""
    db = str(tmp_path / "ledger.db")
    orchestrator, failover = build_stack(market, db)
    monkeypatch.setattr(api, "_ledger", orchestrator.ledger)
    monkeypatch.setattr(api, "_orchestrator", orchestrator)
    monkeypatch.setattr(api, "_failover", failover)
    monkeypatch.setattr(api, "_instrument_master", failover.instrument_master)
    monkeypatch.setattr(api, "_independent_agents", IndependentAgentManager(orchestrator))
    return SimpleNamespace(db=db, orchestrator=orchestrator, client=TestClient(api.app, headers=HEADERS))


def timed(market, call):
    before = market.now
    response = call()
    assert response.status_code == 200, response.text
    return response.json(), (market.now - before).total_seconds()


def test_every_home_screen_request_answers_before_the_app_gives_up(market, web):
    for path in ("/api/health", "/api/market/quotes", "/api/scanner/run", "/api/portfolio/analytics", "/api/trades",
                 "/api/autonomy/status", "/api/demo-account", "/api/intelligence/overview", "/api/agents/dashboard"):
        body, seconds = timed(market, lambda: web.client.get(path))
        assert seconds < APP_TIMEOUT, f"{path} took {seconds:.1f}s"
        if path == "/api/scanner/run":
            assert body["setups"]  # as many as fit in the time, not none


def test_scanner_serves_the_workers_scan_without_touching_the_broker(market, web):
    worker, failover = build_stack(market, web.db)
    run_single_worker_tick(worker, failover)
    calls = (market.quote_calls, len(market.history_calls))
    body, _ = timed(market, lambda: web.client.get("/api/scanner/run"))
    assert len(body["setups"]) == 25
    assert {"symbol", "ltp", "bias", "stop_loss", "target_price", "order_flow"} <= set(body["setups"][0])
    assert (market.quote_calls, len(market.history_calls)) == calls
    market.now += timedelta(minutes=5)  # the worker has stopped: scan here instead of showing old rows
    timed(market, lambda: web.client.get("/api/scanner/run"))
    assert len(market.history_calls) > calls[1]


def test_api_shows_the_progress_of_the_worker_process(market, web):
    worker, failover = build_stack(market, web.db)
    run_single_worker_tick(worker, failover)
    status = web.client.get("/api/autonomy/status").json()
    assert status["current_agent_state"] == "MONITORING" and status["last_scan_at"]
    used = sum(t["allocated_risk"] for t in worker.ledger.get_open_trades())
    assert status["daily_risk_consumed"] == pytest.approx(used, abs=0.01) and used > 0
    dashboard = web.client.get("/api/agents/dashboard").json()
    assert (dashboard["current_regime"], dashboard["total_cycles_run"]) == ("STRONG_BULLISH", 1)


def test_worker_cannot_undo_a_pause_pressed_during_its_cycle(market, web, monkeypatch):
    worker, failover = build_stack(market, web.db)
    history = failover.get_historical_candles

    def user_presses_pause(*args, **kwargs):
        web.client.post("/api/autonomy/pause")
        return history(*args, **kwargs)

    monkeypatch.setattr(failover, "get_historical_candles", user_presses_pause)
    summary = run_single_worker_tick(worker, failover)
    assert summary["cycle"]["new_orders"] == []
    assert worker.ledger.get_open_trades() == []
    assert web.client.get("/api/autonomy/status").json()["emergency_pause"] is True
    assert build_stack(market, web.db)[0].control.emergency_pause is True  # and it survives a restart


def test_api_restarted_at_night_is_not_stuck_with_the_nights_disconnected_feed(market, web):
    market.last_trade_age = {sym: 40000 for sym in [*SYMBOLS, "NIFTY", "BANKNIFTY", "INDIAVIX"]}
    worker, failover = build_stack(market, web.db)
    run_single_worker_tick(worker, failover)
    assert worker.control.provider_connected is False
    assert build_stack(market, web.db)[0].check_fail_safes() is None


def test_manual_trade_is_filled_at_the_market_not_at_the_price_on_screen(market, web):
    order = {"symbol": "STOCK000", "entry_price": 198.0, "stop_loss": 196.0, "target_price": 206.0, "proposed_risk": 500}
    filled, _ = timed(market, lambda: web.client.post("/api/paper/execute", json=order))
    assert filled["order"]["entry_price"] == 200.0
    late = web.client.post("/api/paper/execute", json={**order, "symbol": "STOCK001", "entry_price": 190.0})
    assert late.status_code == 400 and "Price has moved" in late.json()["detail"]


def test_android_app_may_send_put_requests():
    preflight = TestClient(api.app).options("/api/demo-account/config", headers={
        "Origin": "https://localhost", "Access-Control-Request-Method": "PUT",
        "Access-Control-Request-Headers": "content-type,x-stockyari-api-key"})
    assert preflight.status_code == 200
    assert "PUT" in preflight.headers["access-control-allow-methods"]


def test_instrument_counts_pages_and_derivatives_filter(market, web):
    api._instrument_master.ingest_segment_records(
        [listing("STOCK00026DECFUT", "9001", "nse_fo", "FUTSTK", underlying_symbol="STOCK000", expiry="2026-12-29")],
        "nse_fo", "KOTAK_NEO_API")
    counts = web.client.get("/api/instruments/counts").json()
    assert counts["active_total"] == 91
    assert counts["by_exchange_segment"] == {"NSE:EQUITY": 90, "NSE:FUTSTK": 1}
    assert web.client.get("/api/instruments/search?q=STOCK&limit=20&exchange=NSE").json()["pages"] == 5
    futures = web.client.get("/api/instruments/search?q=STOCK&exchange=NFO").json()["instruments"]
    assert [f["symbol"] for f in futures] == ["STOCK00026DECFUT"]


def test_search_lists_nse_first_and_shows_the_contract_lot(market, web):
    master = api._instrument_master
    master.ingest_segment_records([listing("STOCK000", "500000", "bse_cm")], "bse_cm", "KOTAK_NEO_API")
    master.ingest_segment_records([listing("STOCK00026DECFUT", "9001", "nse_fo", "FUTSTK", underlying_symbol="STOCK000",
                                           expiry="2026-12-29", lot_size=500)], "nse_fo", "KOTAK_NEO_API")
    master.refresh_fno_flags()
    found = web.client.get("/api/instruments/search?q=STOCK000&limit=2").json()["instruments"]
    assert [(i["exchange"], i["is_fo_eligible"], i["lot_size"]) for i in found] == [("NSE", True, 500), ("BSE", False, 1)]


def test_live_updates_carry_the_same_fields_as_the_quotes_request(market, web):
    with web.client.websocket_connect("/ws/quotes") as ws:
        ws.send_json({"type": "auth", "api_key": HEADERS["X-Stockyari-API-Key"]})
        pushed = ws.receive_json()["quotes"]["NIFTY"]
    assert pushed.keys() == web.client.get("/api/market/quotes").json()["quotes"]["NIFTY"].keys()
    assert (pushed["bid"], pushed["volume"]) == (24599.95, 900000)


def test_health_shows_market_updates_and_notices_a_dead_worker(market, web):
    run_single_worker_tick(*build_stack(market, web.db))
    health = web.client.get("/api/health").json()
    assert health["worker_heartbeat"]["status"] == "RUNNING"
    assert health["last_market_data_update"].startswith("2026-12-22T10:3")
    market.now += timedelta(minutes=6)
    assert web.client.get("/api/health").json()["worker_heartbeat"]["status"] == "STALLED"


def test_health_reports_the_brokers_last_error(market, web):
    assert web.client.get("/api/health").json()["latest_error"] is None
    api._failover.kotak.last_error = "Kotak Neo TOTP login failed (ValueError)"
    assert "TOTP login failed" in web.client.get("/api/health").json()["latest_error"]
