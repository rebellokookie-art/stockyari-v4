"""PostgreSQL, the production database. Runs when TEST_POSTGRES_URL names a server on which databases may be created."""
import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from app.autonomy.orchestrator import AutonomousOrchestrator
from app.portfolio.ledger_store import PersistentLedgerStore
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
    assert store.engine.dialect.name == "postgresql"
    assert store.load_state("worker") == {"started": True}
    with store.engine.connect() as db:
        assert db.scalar(sa.text("SELECT version_num FROM alembic_version")) == "0005_instrument_master"


def test_two_processes_cannot_open_the_same_symbol_or_share_a_slot(database):
    desks = [AutonomousOrchestrator(PersistentLedgerStore("unused.db")) for _ in range(4)]
    desks[0].demo_account.update_config(starting_capital=10_000_000)
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda i: enter(desks[i], "ABC", risk=100 + i), range(4)))
        waits = sorted(pool.map(lambda desk: desk.ledger.reserve_slot("history", 1.0, 10), desks))
    assert [r["approved"] for r in results].count(True) == 1
    assert len(desks[0].ledger.get_open_trades()) == 1
    assert waits == pytest.approx([0, 1, 2, 3], abs=0.5)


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
