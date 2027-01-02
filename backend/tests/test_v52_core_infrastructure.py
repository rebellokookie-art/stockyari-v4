from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.autonomy.orchestrator import AutonomousOrchestrator
from app.data.failover_manager import MarketDataFailoverManager
from app.main import app
from app.models.schemas import AssetType, DataStatus, MarketDataRecord, MarketRegime, Side, TradeProposal
from app.portfolio.ledger_store import PersistentLedgerStore, TradeConflict
from app.security import get_api_secret

IST = ZoneInfo("Asia/Kolkata")


def _live_quote(sym: str = "RELIANCE", ltp: float = 1000.0, now: datetime | None = None) -> MarketDataRecord:
    now = now or datetime(2027, 1, 1, 10, 30, tzinfo=IST)
    return MarketDataRecord(
        symbol=sym,
        ltp=ltp,
        source="KOTAK_NEO_API",
        exchange_timestamp=now,
        received_timestamp=now,
        status=DataStatus.LIVE,
        bid=ltp - 0.5,
        ask=ltp + 0.5,
        bid_qty=500,
        ask_qty=500,
        volume=100000,
    )


def test_optimistic_locking_blocks_stale_monitor_overwrite_after_partial_close(tmp_path):
    ledger = PersistentLedgerStore(str(tmp_path / "opt_lock.db"))
    orch = AutonomousOrchestrator(ledger)
    now = datetime(2027, 1, 1, 10, 30, tzinfo=IST)
    q = _live_quote("RELIANCE", 1000.0, now=now)
    prop = TradeProposal("P-LOCK-1", "RELIANCE", AssetType.EQUITY_INTRADAY, Side.BUY, "T", 1000.0, 990.0, 1030.0, 1000.0, MarketRegime.STRONG_BULLISH, "x")
    res = orch.execute_validated_proposal(prop, q, now)
    assert res["approved"] is True
    oid = res["order"]["order_id"]

    # Monitor reads open trades BEFORE partial exit (version=1)
    stale_snapshot = ledger.get_open_trades()[0]
    assert stale_snapshot["version"] == 1

    # Concurrent partial exit of 5 shares succeeds and bumps version to 2
    part = orch.partial_close_trade_by_id(oid, 5, 1020.0, now_ist=now + timedelta(minutes=2))
    assert part is not None
    assert part["quantity"] == 5
    assert part["net_pnl"] > 0
    assert part["version"] == 2

    # Stale monitor tries to save trailing SL update from v1 -> blocked cleanly!
    assert orch._apply_trailing_sl(stale_snapshot, 1020.0) is True
    with pytest.raises(TradeConflict):
        ledger.save_trade(stale_snapshot)

    preserved = ledger.get_trade(oid)
    assert preserved is not None
    assert preserved["quantity"] == 5
    assert preserved["net_pnl"] > 0
    assert len(preserved["trade_context"]["partial_exits"]) == 1


def test_concurrent_partial_closes_never_over_exit_or_corrupt_balance(tmp_path):
    ledger = PersistentLedgerStore(str(tmp_path / "concurrent_partial.db"))
    orch1 = AutonomousOrchestrator(ledger)
    orch2 = AutonomousOrchestrator(ledger)
    now = datetime(2027, 1, 1, 10, 30, tzinfo=IST)
    q = _live_quote("INFY", 1000.0, now=now)
    prop = TradeProposal("P-CONC-1", "INFY", AssetType.EQUITY_INTRADAY, Side.BUY, "T", 1000.0, 990.0, 1030.0, 1000.0, MarketRegime.STRONG_BULLISH, "x")
    res = orch1.execute_validated_proposal(prop, q, now)
    oid = res["order"]["order_id"]
    orig_qty = res["order"]["quantity"]

    results = []
    barrier = threading.Barrier(2)

    def _worker(orch_inst):
        barrier.wait()
        out = orch_inst.partial_close_trade_by_id(oid, orig_qty - 2, 1015.0, now_ist=now + timedelta(minutes=1))
        results.append(out)

    t1 = threading.Thread(target=_worker, args=(orch1,))
    t2 = threading.Thread(target=_worker, args=(orch2,))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    final = ledger.get_trade(oid)
    assert final is not None
    assert final["quantity"] >= 0
    # Combined exited quantity never exceeds original quantity
    partials = final["trade_context"].get("partial_exits") or []
    closed_remainder = int(final["quantity"]) if final["status"] != "OPEN" else 0
    remaining_open = int(final["quantity"]) if final["status"] == "OPEN" else 0
    exited_total = sum(p["qty"] for p in partials) + closed_remainder
    assert exited_total + remaining_open == orig_qty


def test_duplicate_proposal_rejected_after_worker_restart(tmp_path):
    db_file = str(tmp_path / "restart_idem.db")
    now = datetime(2027, 1, 1, 10, 30, tzinfo=IST)
    q = _live_quote("TCS", 1000.0, now=now)
    prop = TradeProposal("IDEM-PROP-1", "TCS", AssetType.EQUITY_INTRADAY, Side.BUY, "T", 1000.0, 990.0, 1030.0, 1000.0, MarketRegime.STRONG_BULLISH, "x")

    ledger1 = PersistentLedgerStore(db_file)
    orch1 = AutonomousOrchestrator(ledger1)
    r1 = orch1.execute_validated_proposal(prop, q, now)
    assert r1["approved"] is True

    # Simulate process restart with new ledger/orchestrator pointing at same DB
    ledger2 = PersistentLedgerStore(db_file)
    orch2 = AutonomousOrchestrator(ledger2)
    orch2.recover_and_reconcile_on_restart()
    r2 = orch2.execute_validated_proposal(prop, q, now + timedelta(seconds=5))
    assert r2["approved"] is False


def test_shared_broker_session_synced_across_processes_encrypted(tmp_path):
    db_file = str(tmp_path / "shared_sess.db")
    ledger_api = PersistentLedgerStore(db_file)
    fm_api = MarketDataFailoverManager()
    fm_api.attach_session_store(ledger_api)
    fm_api.upstox.set_access_token("upstox-secret-live-token-xyz")
    fm_api.persist_upstox_session()

    # Raw DB row must NOT expose plaintext access token
    raw_row = ledger_api.load_state("shared_broker_session:upstox")
    assert raw_row is not None
    assert "upstox-secret-live-token-xyz" not in json.dumps(raw_row)

    # Separate worker process picks up token automatically via DB session store
    ledger_worker = PersistentLedgerStore(db_file)
    fm_worker = MarketDataFailoverManager()
    fm_worker.attach_session_store(ledger_worker)
    assert fm_worker.upstox.access_token == "upstox-secret-live-token-xyz"
    assert fm_worker.upstox.is_healthy() is True


def test_settings_allowlist_blocks_arbitrary_or_risk_keys():
    client = TestClient(app)
    headers = {"X-Stockyari-API-Key": get_api_secret()}

    # Valid allowlisted settings succeed
    r_ok = client.post("/api/settings", json={"settings": {"ui_theme": "dark", "auto_refresh_seconds": 15}}, headers=headers)
    assert r_ok.status_code == 200
    assert r_ok.json()["settings"]["ui_theme"] == "dark"
    # Internal probe key is hidden from GET /api/settings
    assert "__health_persistence_probe__" not in r_ok.json()["settings"]

    # Arbitrary, secret, internal, and risk-bypass keys are rejected with 400
    for bad in (
        {"EXECUTION_MODE": "LIVE"},
        {"__health_persistence_probe__": {"ts": "fake"}},
        {"kotak_mpin": "1234"},
        {"auto_refresh_seconds": 1},  # below minimum 5
        {"ui_theme": True},  # wrong type
    ):
        r_bad = client.post("/api/settings", json={"settings": bad}, headers=headers)
        assert r_bad.status_code == 400
