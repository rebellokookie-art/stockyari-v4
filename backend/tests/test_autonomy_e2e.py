import unittest
from datetime import datetime, timedelta
from app.models.schemas import AssetType, DataStatus, MarketDataRecord, OptionLeg, Side
from app.portfolio.ledger_store import PersistentLedgerStore
from app.autonomy.orchestrator import AutonomousOrchestrator

class TestAutonomousTradingDayE2E(unittest.TestCase):
    def _quote(self, sym, ltp, ts, delay_s=1, status=DataStatus.LIVE):
        return MarketDataRecord(
            symbol=sym, ltp=ltp, source="BROKER_API",
            exchange_timestamp=ts - timedelta(seconds=delay_s),
            received_timestamp=ts, status=status
        )

    def test_full_simulated_trading_day_zero_human_intervention(self):
        ledger = PersistentLedgerStore(":memory:")
        orch = AutonomousOrchestrator(ledger)

        # 1. System starts automatically & reconciles
        self.assertTrue(orch.recover_and_reconcile_on_restart())
        orch.demo_account.update_config(starting_capital=10_000_000)  # so risk limits, not cash, set the size

        # 2. 09:35 IST: Intraday + Swing candidates open; Options is fail-closed pending leg-level exit valuation
        t_open = datetime(2026, 12, 3, 9, 35, 0)
        quotes_open = {
            "TATAMOTORS": self._quote("TATAMOTORS", 100.0, t_open),
            "NIFTY_SPREAD": self._quote("NIFTY_SPREAD", 120.0, t_open),
            "TRENT": self._quote("TRENT", 200.0, t_open),
        }
        candidates = [
            {
                "proposal_id": "AUTO-INT-1", "symbol": "TATAMOTORS",
                "asset_type": AssetType.EQUITY_INTRADAY, "side": Side.BUY,
                "strategy_name": "ORB_HIGH_RVOL", "entry_price": 100.0,
                "stop_loss": 95.0, "target_price": 110.0, "quality_score": 85,
                "reasoning": "RVOL 2.8x above VWAP"
            },
            {
                "proposal_id": "AUTO-OPT-1", "symbol": "NIFTY_SPREAD",
                "asset_type": AssetType.OPTIONS, "side": Side.SELL,
                "strategy_name": "BULL_PUT_SPREAD", "entry_price": 120.0,
                "stop_loss": 160.0, "target_price": 60.0, "quality_score": 80,
                "max_theoretical_loss": 1400.0, "lot_size": 75,
                "option_legs": [
                    OptionLeg("NIFTY24500PE", 24500, "PE", Side.SELL, 120.0, 1, 75),
                    OptionLeg("NIFTY24300PE", 24300, "PE", Side.BUY, 60.0, 1, 75),
                ],
                "reasoning": "High Put OI wall support"
            },
            {
                "proposal_id": "AUTO-SWG-1", "symbol": "TRENT",
                "asset_type": AssetType.EQUITY_SWING, "side": Side.BUY,
                "strategy_name": "VCP_BREAKOUT", "entry_price": 200.0,
                "stop_loss": 190.0, "target_price": 225.0, "quality_score": 90,
                "reasoning": "Multi-week VCP breakout 1:2.5 RR"
            },
        ]

        res_open = orch.run_cycle(t_open, quotes_open, candidates, nifty_change_pct=0.9, vix=13.5)
        self.assertEqual(res_open["status"], "OK")
        self.assertEqual(len(res_open["new_orders"]), 2)  # Intraday + Swing; Options remains disabled
        self.assertLessEqual(orch.risk.intraday_options_allocated_risk, 3000.0)
        self.assertEqual(orch.risk.open_swing_risk, 3000.0)

        # 3. 11:30 IST: TATAMOTORS and TRENT remain open; no option spread was opened
        t_mid = datetime(2026, 12, 3, 11, 30, 0)
        quotes_mid = {
            "TATAMOTORS": self._quote("TATAMOTORS", 105.0, t_mid),
            "NIFTY_SPREAD": self._quote("NIFTY_SPREAD", 95.0, t_mid),
            "TRENT": self._quote("TRENT", 206.0, t_mid),
        }
        res_mid = orch.run_cycle(t_mid, quotes_mid, [], nifty_change_pct=1.0, vix=13.0)
        self.assertEqual(res_mid["exits"], [])

        # 4. 15:00 IST: Intraday auto square-off; Swing (TRENT) preserved overnight
        t_eod = datetime(2026, 12, 3, 15, 0, 0)
        quotes_eod = {
            "TATAMOTORS": self._quote("TATAMOTORS", 111.0, t_eod),
            "NIFTY_SPREAD": self._quote("NIFTY_SPREAD", 80.0, t_eod),
            "TRENT": self._quote("TRENT", 208.0, t_eod),
        }
        res_eod = orch.run_cycle(t_eod, quotes_eod, [], nifty_change_pct=1.1, vix=12.8)
        self.assertTrue(any("EOD_1500_SQUAREOFF" in e for e in res_eod["exits"]))
        open_after_eod = ledger.get_open_trades()
        self.assertEqual(len(open_after_eod), 1)
        self.assertEqual(open_after_eod[0]["symbol"], "TRENT")  # Swing preserved

        # 5. 15:45 IST: Learning engine generates final report
        report = orch.portfolio_agent.generate_eod_learning_report(ledger.get_all_trades())
        self.assertEqual(report["closed_trades"], 1)
        self.assertEqual(report["open_swing_positions"], 1)
        self.assertGreater(report["total_net_pnl"], 0)

    def test_all_unsafe_conditions_block_execution(self):
        ledger = PersistentLedgerStore(":memory:")
        orch = AutonomousOrchestrator(ledger)
        t = datetime(2026, 12, 3, 10, 0, 0)
        live_q = {"INFY": self._quote("INFY", 1500.0, t)}

        # 1. Stale data
        stale_q = {"INFY": self._quote("INFY", 1500.0, t, delay_s=45)}
        self.assertEqual(orch.run_cycle(t, stale_q, [])["status"], "BLOCKED")

        # 2. Provider disconnect
        orch.control.provider_connected = False
        self.assertEqual(orch.run_cycle(t, live_q, [])["status"], "BLOCKED")
        orch.control.provider_connected = True

        # 3. Database unavailable
        ledger.db_available = False
        self.assertEqual(orch.run_cycle(t, live_q, [])["status"], "BLOCKED")
        ledger.db_available = True

        # 4. Invalid instrument master
        orch.control.instrument_master_valid = False
        self.assertEqual(orch.run_cycle(t, live_q, [])["status"], "BLOCKED")
        orch.control.instrument_master_valid = True

        # 5. Order reconciliation failure
        orch.control.reconciled_after_restart = False
        self.assertEqual(orch.run_cycle(t, live_q, [])["status"], "BLOCKED")
        orch.control.reconciled_after_restart = True

        # 6. Backend state inconsistent
        orch.control.backend_consistent = False
        self.assertEqual(orch.run_cycle(t, live_q, [])["status"], "BLOCKED")
        orch.control.backend_consistent = True

        # 7. AI stop-loss loosening attempt blocked
        ok, msg = orch.portfolio_agent.validate_stop_adjustment(Side.BUY, 100.0, 95.0, 92.0)
        self.assertFalse(ok)
        ok_trail, _ = orch.portfolio_agent.validate_stop_adjustment(Side.BUY, 100.0, 95.0, 98.0)
        self.assertTrue(ok_trail)

if __name__ == "__main__":
    unittest.main()
