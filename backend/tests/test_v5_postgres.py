"""PostgreSQL, the production database. Runs when TEST_POSTGRES_URL names a server on which databases may be created."""
import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.autonomy.orchestrator import AutonomousOrchestrator
from app.portfolio.ledger_store import PersistentLedgerStore, TradeConflict
from app.worker import run_single_worker_tick
from tests.market_sim import SimulatedMarket, build_stack, listing
from tests.test_v5_risk_enforcement import enter

SERVER = os.getenv("TEST_POSTGRES_URL", "")
pytestmark = pytest.mark.skipif(not SERVER, reason="TEST_POSTGRES_URL is not set")


@pytest.fixture
def database(monkeypatch):
    """A new, empty database that the app finds through DATABASE_URL, as it does in production."""
    name = f"stockyari_{uuid.uuid4().hex[:12]}"
    admin = sa.create_engine(SERVER, isolation_level="AUTOCOMMIT")
    with admin.connect() as db:
        db.execute(sa.text(f"CREATE DATABASE {name}"))
    url = sa.make_url(SERVER).set(database=name).render_as_string(hide_password=False)
    monkeypatch.setenv("DATABASE_URL", url)
    yield url
    with admin.connect() as db:
        db.execute(sa.text(f"DROP DATABASE {name} WITH (FORCE)"))


def migrate():
    command.upgrade(Config("alembic.ini"), "head")


def start_worker():
    PersistentLedgerStore("unused.db").save_state("worker", {"started": True})


@pytest.mark.parametrize("order", ["web first", "worker first", "together"])
def test_web_and_worker_may_start_in_any_order(database, order):
    if order == "together":
        with ThreadPoolExecutor(2) as pool:
            for job in [pool.submit(start_worker), pool.submit(migrate)]:
                job.result()
    else:
        for step in (migrate, start_worker) if order == "web first" else (start_worker, migrate):
            step()
    store = PersistentLedgerStore("unused.db")
    expected_head = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
    assert expected_head == "0006_v52_optimistic_locking"
    assert store.engine.dialect.name == "postgresql"
    assert store.load_state("worker") == {"started": True}
    with store.engine.connect() as db:
        assert db.scalar(sa.text("SELECT version_num FROM alembic_version")) == expected_head


def test_two_processes_cannot_open_the_same_symbol_or_share_a_slot(database):
    desks = [AutonomousOrchestrator(PersistentLedgerStore("unused.db")) for _ in range(4)]
    desks[0].demo_account.update_config(starting_capital=10_000_000)
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda i: enter(desks[i], "ABC", risk=100 + i), range(4)))
        waits = sorted(pool.map(lambda desk: desk.ledger.reserve_slot("history", 1.0, 10), desks))
    assert [r["approved"] for r in results].count(True) == 1
    assert len(desks[0].ledger.get_open_trades()) == 1
    assert waits == pytest.approx([0, 1, 2, 3], abs=0.5)


def test_postgres_optimistic_locking_and_partial_exit_atomic(database):
    migrate()
    ledger = PersistentLedgerStore("unused.db")
    orch = AutonomousOrchestrator(ledger)
    ledger.save_trade({
        "order_id": "PG-OPT-1",
        "proposal_id": "PROP-PG-1",
        "symbol": "RELIANCE",
        "asset_type": "EQUITY_INTRADAY",
        "side": "BUY",
        "strategy_name": "MOMENTUM_INTRADAY",
        "quantity": 100,
        "entry_price": 2500.0,
        "stop_loss": 2475.0,
        "original_stop_loss": 2475.0,
        "target_price": 2560.0,
        "status": "OPEN",
        "allocated_risk": 2500.0,
        "charges": 20.0,
        "net_pnl": -20.0,
        "opened_at": "2027-01-01T10:00:00+05:30",
        "version": 1,
    })

    # Stale expected_version must be rejected with TradeConflict
    stale = ledger.get_trade("PG-OPT-1")
    assert stale is not None
    stale["stop_loss"] = 2480.0
    ledger.save_trade(stale, expected_version=stale["version"])
    with pytest.raises(TradeConflict):
        ledger.save_trade({**stale, "stop_loss": 2485.0}, expected_version=1)

    # Atomic partial close from 4 concurrent workers via AutonomousOrchestrator
    desks = [AutonomousOrchestrator(PersistentLedgerStore("unused.db")) for _ in range(4)]
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda d: d.partial_close_trade_by_id("PG-OPT-1", 30, 2550.0), desks))
    updated = ledger.get_trade("PG-OPT-1")
    assert updated is not None
    partials = (updated.get("trade_context") or {}).get("partial_exits") or []
    closed_qty = sum(int(p["qty"]) for p in partials)
    assert 0 < closed_qty <= 100
    assert closed_qty + int(updated["quantity"]) == 100
    assert orch.ledger.get_trade("PG-OPT-1") is not None


def test_worker_tick_and_repeated_instrument_sync(database, monkeypatch):
    market = SimulatedMarket([f"STOCK{i:03d}" for i in range(70)])
    market.pin_clock(monkeypatch)
    orchestrator, failover = build_stack(market, "unused.db")
    master = failover.instrument_master
    contracts = [listing(f"STOCK{i:03d}26DECFUT", str(9000 + i), "nse_fo", "FUTSTK", underlying_symbol=f"STOCK{i:03d}",
                         expiry="2026-12-29") for i in range(70)]
    counts = [master.ingest_segment_records(contracts, "nse_fo", "KOTAK_NEO_API") for _ in range(2)]
    assert [(c["inserted"], c["updated"]) for c in counts] == [(70, 0), (0, 70)]
    assert master.refresh_fno_flags() == 70
    assert run_single_worker_tick(orchestrator, failover)["cycle"]["status"] == "OK"
    trades = orchestrator.ledger.get_open_trades()
    assert trades and trades == AutonomousOrchestrator(PersistentLedgerStore("unused.db")).ledger.get_open_trades()
