from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.autonomy.orchestrator import AutonomousOrchestrator
from app.models.schemas import AssetType, DataStatus, MarketDataRecord, MarketRegime, Side, TradeProposal
from app.portfolio.ledger_store import PersistentLedgerStore

NOW = datetime(2026, 12, 11, 10, tzinfo=ZoneInfo('Asia/Kolkata'))
QUOTE = MarketDataRecord('ABC', 100, 'TEST', NOW, NOW, DataStatus.LIVE)
PROP = TradeProposal('first', 'ABC', AssetType.EQUITY_INTRADAY, Side.BUY, 'ORB', 100, 90, 120,
                     2000, MarketRegime.STRONG_BULLISH, 'test')


@pytest.mark.parametrize('change', [dict(target_price=99), dict(proposed_risk=float('nan')),
                                    dict(stop_loss=float('inf')), dict(symbol='OTHER')])
def test_bad_inputs_never_reserve(change):
    agent = AutonomousOrchestrator(PersistentLedgerStore())
    assert not agent.execute_validated_proposal(replace(PROP, **change), QUOTE, NOW)['approved']
    assert agent.risk.remaining_intraday_options_risk == 3000


def test_partial_fill_reserves_only_executed_quantity():
    agent = AutonomousOrchestrator(PersistentLedgerStore())
    agent.demo_account.update_config(starting_capital=10_000_000)  # so risk limits, not cash, set the size
    order = agent.execute_validated_proposal(PROP, replace(QUOTE, ask_qty=25), NOW)['order']
    assert order['quantity'] == 25 and order['allocated_risk'] == 250
    assert agent.risk.remaining_intraday_options_risk == 2750
    assert agent.ledger.get_trade(order['order_id'])['trade_context']['execution']['cancelled'] == 175
    assert not agent.execute_validated_proposal(PROP, QUOTE, NOW)['approved']
    assert agent.risk.remaining_intraday_options_risk == 2750


def test_independent_workers_share_budget_and_never_overwrite(tmp_path):
    db = str(tmp_path / 'ledger.db')
    web, worker = [AutonomousOrchestrator(PersistentLedgerStore(db)) for _ in range(2)]
    web.demo_account.update_config(starting_capital=10_000_000)  # so risk limits, not cash, set the size
    worker.recover_and_reconcile_on_restart()
    worker._refresh_risk_day(NOW)
    first = web.execute_validated_proposal(PROP, QUOTE, NOW)['order']
    other = replace(PROP, symbol='XYZ', proposal_id='second')
    quote = replace(QUOTE, symbol='XYZ')
    assert not worker.execute_validated_proposal(other, quote, NOW)['approved']
    assert not worker.gateway.open_positions
    second = worker.execute_validated_proposal(replace(other, proposal_id='third', proposed_risk=1000), quote, NOW)['order']
    assert second['order_id'] != first['order_id']
    assert len(web.ledger.get_open_trades()) == 2
    web.close_trade_by_id(first['order_id'], 110, now_ist=NOW)
    assert not worker.execute_validated_proposal(replace(PROP, proposal_id='fourth'), QUOTE, NOW)['approved']


def test_stale_and_emergency_stop_block_manual_entries():
    agent = AutonomousOrchestrator(PersistentLedgerStore())
    assert not agent.execute_validated_proposal(PROP, QUOTE, NOW + timedelta(seconds=16))['approved']
    agent.ledger.save_state('emergency_stop_state', {'active': True})
    assert not agent.execute_validated_proposal(PROP, QUOTE, NOW)['approved']
    assert not agent.ledger.get_open_trades()
