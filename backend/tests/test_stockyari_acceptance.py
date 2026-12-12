import unittest
from datetime import datetime, timedelta
from app.models.schemas import (
    AssetType, DataStatus, MarketDataRecord, MarketRegime, OptionLeg, Side, TradeProposal
)
from app.risk.engine import DeterministicRiskEngine
from app.execution.paper_gateway import PaperExecutionGateway
from app.autonomy.orchestrator import AutonomousOrchestrator
from app.portfolio.ledger_store import PersistentLedgerStore
from app.portfolio.india_charges import calculate_indian_charges
from app.strategies.options import analyze_option_chain, black_scholes_greeks
from app.ai.research_agent import parse_and_validate_ai_decision
from app.learning.self_improve import SelfLearningEngine, StrategyVersion
from app.alerts.telegram import TelegramNotifier

class TestStockyariAcceptance(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 3, 10, 15, 0)
        self.live_data = MarketDataRecord(
            symbol="RELIANCE", ltp=1300.0, source="BROKER_API",
            exchange_timestamp=self.now - timedelta(seconds=2),
            received_timestamp=self.now, status=DataStatus.LIVE
        )
        self.risk = DeterministicRiskEngine()
        self.gateway = PaperExecutionGateway()

    def _equity_prop(self, pid, risk_amt, asset=AssetType.EQUITY_INTRADAY, entry=100.0, sl=95.0, tgt=110.0):
        return TradeProposal(
            proposal_id=pid, symbol="TATAMOTORS", asset_type=asset, side=Side.BUY,
            strategy_name="ORB", entry_price=entry, stop_loss=sl, target_price=tgt,
            proposed_risk=risk_amt, market_regime=MarketRegime.STRONG_BULLISH, reasoning="High RVOL breakout"
        )

    def _option_spread_prop(self, pid, max_loss):
        return TradeProposal(
            proposal_id=pid, symbol="NIFTY26DEC24500PE", asset_type=AssetType.OPTIONS, side=Side.SELL,
            strategy_name="BULL_PUT_SPREAD", entry_price=120.0, stop_loss=180.0, target_price=40.0,
            proposed_risk=max_loss, market_regime=MarketRegime.WEAK_BULLISH, reasoning="Put OI wall support",
            option_legs=[
                OptionLeg("NIFTY24500PE", 24500, "PE", Side.SELL, 120.0, 1, 75),
                OptionLeg("NIFTY24300PE", 24300, "PE", Side.BUY, 60.0, 1, 75),
            ],
            max_theoretical_loss=max_loss, lot_size=75
        )

    def test_01_full_intraday_allocation_3000(self):
        res = self.risk.validate_proposal(self._equity_prop("P1", 3000.0), self.live_data, self.now)
        self.assertTrue(res.approved)
        self.assertEqual(res.allocated_risk, 3000.0)
        self.assertEqual(self.risk.remaining_intraday_options_risk, 0.0)

    def test_02_full_options_allocation_3000(self):
        res = self.risk.validate_proposal(self._option_spread_prop("P2", 3000.0), self.live_data, self.now)
        self.assertTrue(res.approved)
        self.assertEqual(self.risk.remaining_intraday_options_risk, 0.0)

    def test_03_split_allocation_intraday_and_options(self):
        r1 = self.risk.validate_proposal(self._equity_prop("P3", 1500.0), self.live_data, self.now)
        r2 = self.risk.validate_proposal(self._option_spread_prop("P4", 1500.0), self.live_data, self.now)
        r3 = self.risk.validate_proposal(self._equity_prop("P5", 500.0), self.live_data, self.now)
        self.assertTrue(r1.approved)
        self.assertTrue(r2.approved)
        self.assertFalse(r3.approved)

    def test_04_daily_loss_warning_2400_and_lock_3000(self):
        w = self.risk.update_intraday_options_mtm(-2450.0, 0.0)
        self.assertTrue(any("RISK_WARNING_2400" in a for a in w))
        l = self.risk.update_intraday_options_mtm(-3000.0, 0.0)
        self.assertTrue(any("DAILY_LOSS_LOCK_3000" in a for a in l))
        res = self.risk.validate_proposal(self._equity_prop("P6", 500.0), self.live_data, self.now)
        self.assertFalse(res.approved)

    def test_05_swing_3000_cap_and_rr_validation(self):
        # Valid 1:2.5 swing
        valid = self._equity_prop("S1", 3000.0, AssetType.EQUITY_SWING, entry=200.0, sl=190.0, tgt=225.0)
        res = self.risk.validate_proposal(valid, self.live_data, self.now)
        self.assertTrue(res.approved)
        self.assertEqual(res.approved_quantity, 300)
        # Aggregate swing limit (default 3000) blocks second swing trade
        second = self._equity_prop("S2", 3000.0, AssetType.EQUITY_SWING, entry=200.0, sl=190.0, tgt=230.0)
        res2 = self.risk.validate_proposal(second, self.live_data, self.now)
        self.assertFalse(res2.approved)

    def test_06_unhedged_short_option_blocked(self):
        naked = TradeProposal(
            proposal_id="OPT_NAKED", symbol="NIFTY24500CE", asset_type=AssetType.OPTIONS, side=Side.SELL,
            strategy_name="NAKED_SHORT", entry_price=100.0, stop_loss=150.0, target_price=20.0,
            proposed_risk=1500.0, market_regime=MarketRegime.SIDEWAYS, reasoning="Naked sell",
            option_legs=[OptionLeg("NIFTY24500CE", 24500, "CE", Side.SELL, 100.0, 1, 75)],
            max_theoretical_loss=1500.0, lot_size=75
        )
        res = self.risk.validate_proposal(naked, self.live_data, self.now)
        self.assertFalse(res.approved)

    def test_07_stale_and_invalid_data_blocked(self):
        stale = MarketDataRecord("INFY", 1500.0, "BROKER", self.now - timedelta(seconds=45), self.now, DataStatus.DELAYED)
        res = self.risk.validate_proposal(self._equity_prop("P7", 1000.0), stale, self.now)
        self.assertFalse(res.approved)

    def test_08_cutoff_1450_and_squareoff_1500_preserves_swing(self):
        late = datetime(2026, 12, 3, 14, 51, 0)
        res = self.risk.validate_proposal(self._equity_prop("P8", 1000.0), self.live_data, late)
        self.assertFalse(res.approved)
        # Open one intraday + one swing
        self.gateway.execute_paper_order(self._equity_prop("INT1", 1000.0), 100, self.now)
        self.gateway.execute_paper_order(self._equity_prop("SWG1", 3000.0, AssetType.EQUITY_SWING), 300, self.now)
        closed = self.gateway.force_intraday_squareoff(datetime(2026, 12, 3, 15, 0, 0))
        self.assertEqual(len(closed), 1)
        self.assertEqual(len(self.gateway.open_positions), 1)  # Swing preserved

    def test_09_partial_fill_spread_recovery_and_duplicate_guard(self):
        spread = self._option_spread_prop("SP1", 1500.0)
        order = self.gateway.execute_paper_order(spread, 1, self.now, simulate_partial_leg_failure=True)
        self.assertEqual(order.status, "RECOVERED_FLAT")
        with self.assertRaises(ValueError):
            self.gateway.execute_paper_order(spread, 1, self.now)

    def test_10_ai_malformed_json_and_zero_trade_and_risk_override(self):
        with self.assertRaises(ValueError):
            parse_and_validate_ai_decision("{bad json")
        no_trade = parse_and_validate_ai_decision(
            '{"market_regime":"UNCERTAIN","decision":"NO_TRADE","selected_strategy":"NONE","asset_type":"EQUITY_INTRADAY","proposed_risk":0,"entry":0,"stop_loss":0,"target":0,"reasoning":"Choppy","catalyst_risk":"HIGH","risk_flags":["CHOP"]}'
        )
        self.assertEqual(no_trade["decision"], "NO_TRADE")
        override = self._equity_prop("OVR1", 5000.0)
        self.assertFalse(self.risk.validate_proposal(override, self.live_data, self.now).approved)

    def test_11_2026_indian_charges_and_options_analytics(self):
        opt_charges = calculate_indian_charges("OPTIONS", 10000.0, 12000.0)
        self.assertEqual(opt_charges["schedule_version"], "2026.04.01")
        self.assertEqual(opt_charges["stt"], 18.0)  # 0.15% of 12,000 = 18
        greeks = black_scholes_greeks(24500, 24500, 7/365, 0.065, 0.14, "CE")
        self.assertGreater(greeks["price"], 0)
        chain_stats = analyze_option_chain([
            {"strike": 24400, "ce_oi": 1000, "pe_oi": 5000, "ce_vol": 200, "pe_vol": 600},
            {"strike": 24500, "ce_oi": 4000, "pe_oi": 4000, "ce_vol": 500, "pe_vol": 500},
            {"strike": 24600, "ce_oi": 6000, "pe_oi": 1000, "ce_vol": 800, "pe_vol": 100},
        ])
        self.assertEqual(chain_stats["call_wall"], 24600)
        self.assertEqual(chain_stats["put_wall"], 24400)

    def test_12_self_learning_promotion_and_rollback_and_telegram_outage(self):
        learner = SelfLearningEngine()
        cand = StrategyVersion("v1.1", {"rvol_min": 2.2}, approved_by_human=False)
        self.assertFalse(learner.evaluate_promotion(cand, 1.8, 50, 1200.0))  # Needs human approval
        cand.approved_by_human = True
        self.assertTrue(learner.evaluate_promotion(cand, 1.8, 50, 1200.0))
        self.assertEqual(learner.active_version.version, "v1.1")
        learner.rollback()
        self.assertEqual(learner.active_version.version, "v1.0")
        tg = TelegramNotifier()
        self.assertFalse(tg.send_safe("Test alert", simulate_outage=True))  # Never raises

    def test_13_active_orchestrator_profit_does_not_replenish_daily_budget(self):
        ledger = PersistentLedgerStore(":memory:")
        orch = AutonomousOrchestrator(ledger)
        now = self.now
        quote = MarketDataRecord(
            symbol="TATAMOTORS", ltp=100.0, source="BROKER_API",
            exchange_timestamp=now - timedelta(seconds=2),
            received_timestamp=now, status=DataStatus.LIVE
        )
        proposal = self._equity_prop("NO-REPLENISH-ACTIVE", 1000.0, entry=100.0, sl=90.0, tgt=120.0)
        opened = orch.execute_validated_proposal(proposal, quote, now)
        self.assertTrue(opened["approved"])
        self.assertEqual(orch.risk.remaining_intraday_options_risk, 2000.0)

        orch.close_trade_by_id(opened["order"]["order_id"], 120.0, now_ist=now)
        self.assertEqual(orch.risk.remaining_intraday_options_risk, 2000.0)

    def test_14_active_orchestrator_blocks_options_until_leg_level_exit_valuation(self):
        ledger = PersistentLedgerStore(":memory:")
        orch = AutonomousOrchestrator(ledger)
        proposal = self._option_spread_prop("OPTIONS-MTM-NOT-READY", 1000.0)
        result = orch.execute_validated_proposal(proposal, self.live_data, self.now)
        self.assertFalse(result["approved"])
        self.assertIn("leg-level mark-to-market", result["reason"])
        self.assertEqual(orch.risk.intraday_options_allocated_risk, 0.0)
        self.assertEqual(ledger.get_open_trades(), [])

if __name__ == "__main__":
    unittest.main()
