"""Every limit is checked on the real execution path, not on the risk engine alone."""
from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.autonomy.orchestrator import AutonomousOrchestrator
from app.models.schemas import AssetType, DataStatus, MarketDataRecord, MarketRegime, Side, TradeProposal
from app.portfolio.ledger_store import PersistentLedgerStore

NOW = datetime(2026, 12, 22, 10, 30, tzinfo=ZoneInfo("Asia/Kolkata"))


def quote(symbol, price=100.0, at=NOW):
    return MarketDataRecord(symbol, price, "TEST", at, at, DataStatus.LIVE)


def proposal(symbol, risk=100.0, swing=False, agent_id=None):
    return TradeProposal(
        f"P-{symbol}-{risk}-{agent_id}", symbol, AssetType.EQUITY_SWING if swing else AssetType.EQUITY_INTRADAY,
        Side.BUY, "TEST", 100.0, 90.0, 130.0, risk, MarketRegime.STRONG_BULLISH, "test",
        trade_context={"agent_id": agent_id} if agent_id else {},
    )


@pytest.fixture
def ledger(tmp_path):
    return PersistentLedgerStore(str(tmp_path / "ledger.db"))


@pytest.fixture
def desk(ledger):
    """Funded well enough that the limits under test decide, not the cash."""
    orchestrator = AutonomousOrchestrator(ledger)
    orchestrator.recover_and_reconcile_on_restart()
    orchestrator.demo_account.update_config(starting_capital=10_000_000)
    return orchestrator


def enter(orchestrator, symbol, at=NOW, manual=False, **kwargs):
    return orchestrator.execute_validated_proposal(proposal(symbol, **kwargs), quote(symbol, at=at), at, manual=manual)


def lose(orchestrator, symbol, at, exit_price=95.0):
    opened = enter(orchestrator, symbol, at=at)
    assert opened["approved"], opened["reason"]
    return orchestrator.close_trade_by_id(opened["order"]["order_id"], exit_price, now_ist=at)


def test_sixth_intraday_and_fourth_swing_position_are_refused(desk):
    assert all(enter(desk, f"DAY{i}")["approved"] for i in range(5))
    assert "Max concurrent intraday" in enter(desk, "DAY5")["reason"]
    assert all(enter(desk, f"SWING{i}", swing=True)["approved"] for i in range(3))
    assert "Max concurrent swing" in enter(desk, "SWING3", swing=True)["reason"]


def test_third_position_in_one_sector_is_refused(desk):
    assert enter(desk, "HDFCBANK")["approved"] and enter(desk, "AXISBANK")["approved"]
    assert "sector limit" in enter(desk, "ICICIBANK")["reason"]
    assert enter(desk, "TCS")["approved"]


def test_three_losses_in_a_row_stop_entries_for_the_session_even_after_a_restart(desk, ledger):
    for i in range(3):
        lose(desk, f"LOSS{i}", NOW + timedelta(minutes=i))
    later = NOW + timedelta(minutes=5)
    assert "Consecutive-loss protection" in enter(desk, "NEXT", at=later)["reason"]

    restarted = AutonomousOrchestrator(PersistentLedgerStore(ledger.db_path))
    restarted.refresh_risk(later)
    assert "Consecutive-loss protection" in enter(restarted, "NEXT", at=later, risk=101)["reason"]
    assert enter(restarted, "NEXT", at=NOW + timedelta(days=1), risk=102)["approved"]


def test_a_win_ends_the_loss_streak(desk):
    winner = enter(desk, "WINNER")["order"]["order_id"]
    for i in range(3):
        lose(desk, f"LOSS{i}", NOW + timedelta(minutes=i))
    desk.close_trade_by_id(winner, 120.0, now_ist=NOW + timedelta(minutes=4))
    assert enter(desk, "NEXT", at=NOW + timedelta(minutes=5))["approved"]


@pytest.mark.parametrize("agent_id", [None, "order_flow"])
def test_autonomous_trades_stay_within_their_own_wallet(ledger, agent_id):
    desk = AutonomousOrchestrator(ledger)  # default account: ₹1,00,000, ₹10,000 per agent
    order = enter(desk, "ABC", risk=2000, agent_id=agent_id)["order"]
    assert order["quantity"] == 100  # risk alone would have allowed 200 shares, twice the wallet
    assert "Insufficient virtual capital" in enter(desk, "XYZ", risk=500, agent_id=agent_id)["reason"]
    assert enter(desk, "XYZ", risk=501, agent_id="trade_review")["approved"]
    assert desk.risk.intraday_options_allocated_risk == pytest.approx(1000 + 500)


def test_manual_trade_may_use_the_whole_account_but_no_more(ledger):
    desk = AutonomousOrchestrator(ledger)
    desk.demo_account.update_config(starting_capital=15_000)
    assert enter(desk, "ABC", risk=2000, manual=True)["order"]["quantity"] == 150
    assert "Insufficient virtual capital" in enter(desk, "XYZ", manual=True)["reason"]


def test_pause_stops_a_cycle_that_is_already_running_but_not_the_operator(desk):
    assert enter(desk, "FIRST")["approved"]
    # The API process saves the pause while the worker is between two entries.
    desk.ledger.save_state("autonomy_control", {"emergency_pause": True, "master_autonomous_mode": True})
    assert enter(desk, "SECOND")["reason"] == "Autonomy paused or disabled."
    assert enter(desk, "SECOND", manual=True)["approved"]
    desk.ledger.save_state("emergency_stop_state", {"active": True})
    assert not enter(desk, "THIRD", manual=True)["approved"]


@pytest.mark.parametrize("agent_id", [None, "order_flow"])
def test_strategy_switches_apply_to_the_agents_too(desk, agent_id):
    desk.set_operator_controls(intraday_enabled=False)
    assert enter(desk, "ABC", agent_id=agent_id)["reason"] == "Intraday trading is switched off."
    assert enter(desk, "ABC", agent_id=agent_id, swing=True)["approved"]
    desk.set_operator_controls(intraday_enabled=True, swing_enabled=False)
    assert enter(desk, "XYZ", agent_id=agent_id, swing=True)["reason"] == "Swing trading is switched off."
    assert enter(desk, "XYZ", agent_id=agent_id)["approved"]


def test_partial_exit_losses_count_at_once_and_do_not_free_daily_budget(desk):
    order = enter(desk, "ABC", risk=3000)["order"]
    desk.partial_close_trade_by_id(order["order_id"], order["quantity"] - 1, 89.0, now_ist=NOW)
    assert desk.risk.daily_loss_locked  # ₹3,289 lost before charges, with one share still open
    assert desk.risk.remaining_intraday_options_risk == 0
    assert "loss lock" in enter(desk, "XYZ")["reason"]

    restarted = AutonomousOrchestrator(PersistentLedgerStore(desk.ledger.db_path))
    restarted.refresh_risk(NOW)
    assert restarted.risk.daily_loss_locked


def test_trade_explanation_states_the_real_risk(desk):
    order = enter(desk, "ABC", risk=500)["order"]
    detail = desk.get_trade_detail(order["order_id"])
    assert detail["allocated_risk"] == 500
    assert "Allocated risk ₹500.00" in detail["risk_reward_and_check"]["summary"]


def test_partial_swing_exit_releases_its_share_of_swing_risk(desk):
    order = enter(desk, "ABC", risk=3000, swing=True)["order"]
    desk.partial_close_trade_by_id(order["order_id"], 100, 110.0, now_ist=NOW)
    desk.refresh_risk(NOW)
    assert desk.risk.open_swing_risk == pytest.approx(2000)
