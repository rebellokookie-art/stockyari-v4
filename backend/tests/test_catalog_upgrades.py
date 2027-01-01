from datetime import datetime, timedelta
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from app.data.failover_manager import MarketDataFailoverManager
from app.data.instrument_master import InstrumentMasterService
from app.portfolio.ledger_store import PersistentLedgerStore


@pytest.mark.parametrize('legacy', ['0003_dynamic_instruments', '0003_agent_supervisor_and_option_legs', None])
def test_upgrade_preserves_existing_data(tmp_path, monkeypatch, legacy):
    url = f"sqlite:///{tmp_path}/ledger.db"
    monkeypatch.setenv('DATABASE_URL', url)
    config = Config('alembic.ini')
    command.upgrade(config, '0002_telegram_delivery_logs')
    engine = sa.create_engine(url)
    with engine.begin() as db:
        if legacy:
            db.execute(sa.text('UPDATE alembic_version SET version_num=:revision'), {'revision': legacy})
        db.execute(sa.text("INSERT INTO ledger_trades (order_id,proposal_id,symbol,asset_type,side,strategy_name,quantity,entry_price,stop_loss,original_stop_loss,target_price,allocated_risk,status,opened_at) VALUES ('keep','p','ABC','EQUITY_INTRADAY','BUY','manual',1,10,9,9,12,1,'OPEN','2026-12-09')"))
    command.upgrade(config, 'head')
    command.upgrade(config, 'head')
    with engine.connect() as db:
        assert db.execute(sa.text('SELECT order_id, target_2 FROM ledger_trades')).one() == ('keep', None)
        assert sa.inspect(db).has_table('instruments')


def test_migrations_accept_a_database_the_worker_created_first(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path}/ledger.db"
    monkeypatch.setenv('DATABASE_URL', url)
    PersistentLedgerStore('unused.db').save_state('kept', {'value': 1})
    command.upgrade(Config('alembic.ini'), 'head')
    assert PersistentLedgerStore('unused.db').load_state('kept') == {'value': 1}
    with sa.create_engine(url).connect() as db:
        assert db.scalar(sa.text('SELECT version_num FROM alembic_version')) == '0006_v52_optimistic_locking'
        cols = {c["name"] for c in sa.inspect(db).get_columns("ledger_trades")}
        assert "version" in cols


def test_unrecognized_catalog_is_not_dropped(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path}/legacy.db"
    monkeypatch.setenv('DATABASE_URL', url)
    engine = sa.create_engine(url)
    with engine.begin() as db:
        db.execute(sa.text("CREATE TABLE instruments AS SELECT 'keep' AS symbol"))
    with pytest.raises(RuntimeError, match='instrument_uid'):
        command.upgrade(Config('alembic.ini'), 'head')
    with engine.connect() as db:
        assert db.scalar(sa.text('SELECT symbol FROM instruments')) == 'keep'


def test_partial_snapshot_preserves_instruments():
    master = InstrumentMasterService(PersistentLedgerStore().SessionLocal)
    rows = [dict(exchange='NSE', exchange_segment='nse_cm', instrument_type='EQUITY',
                 trading_symbol=s, company_name=s, lot_size=1, tick_size=0.05) for s in ('ABC','XYZ','DEF')]
    master.ingest_segment_records(rows, 'nse_cm', 'KOTAK_NEO_API')
    result = master.ingest_segment_records(rows[:2], 'nse_cm', 'UPSTOX_API')
    assert result['delisted'] == 0 and master.get_instrument('DEF')


def test_chain_failover_is_expiry_specific_and_never_implicitly_sample():
    primary, backup = Mock(), Mock()
    primary.get_option_chain.side_effect = TimeoutError()
    backup.get_option_chain.return_value = {'spot': 100, 'chain': [{'strike': 100}], 'data_status': 'DELAYED'}
    manager = MarketDataFailoverManager(primary, backup)
    # Expiries are relative to today: the app correctly refuses expired chains, so a fixed date is a time bomb.
    today = datetime.now(ZoneInfo('Asia/Kolkata')).date()
    near, later, expired = ((today + timedelta(days=d)).isoformat() for d in (7, 14, -1))
    assert manager.get_option_chain('NIFTY', near)['data_status'] == 'DELAYED'
    assert manager.get_option_chain('NIFTY', expired)['data_status'] == 'UNAVAILABLE'
    primary.is_healthy.return_value = backup.is_healthy.return_value = False
    assert manager.get_option_chain('NIFTY', near)['data_status'] == 'CACHED'
    assert manager.get_option_chain('NIFTY', later)['data_status'] == 'UNAVAILABLE'
