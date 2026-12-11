import unittest
from app.risk.reservations import RiskReservationLedger
from app.strategies.intraday import evaluate_intraday_setup
from app.strategies.swing import evaluate_swing_setup
from app.strategies.options_payoff import calculate_defined_risk_payoff
from app.data.providers import DemoMarketDataProvider, KotakNeoDataAdapter, UpstoxDataAdapter, ZerodhaKiteDataAdapter
from app.models.schemas import DataStatus, OptionLeg, Side
from app.security import get_api_secret, is_authorized_api_key

class TestStockyariV3Upgrade(unittest.TestCase):
    def test_01_profits_never_replenish_daily_risk_budget(self):
        res = RiskReservationLedger(daily_budget=3000.0)
        self.assertTrue(res.reserve("ORD-1", 2000.0))
        self.assertEqual(res.remaining_daily_budget, 1000.0)
        released = res.confirm_close_and_reconcile("ORD-1", realized_pnl=5000.0)
        self.assertEqual(released, 2000.0)
        self.assertEqual(res.remaining_daily_budget, 1000.0)
        self.assertFalse(res.reserve("ORD-2", 1500.0))
        self.assertTrue(res.reserve("ORD-3", 1000.0))

    def test_02_intraday_and_swing_strategy_scanners(self):
        closes = [100, 101, 102, 103, 105, 107]
        highs = [101, 102, 103, 104, 106, 108]
        lows = [99, 100, 101, 102, 104, 106]
        vols = [1000, 1100, 1200, 1300, 1500, 3500]
        setup = evaluate_intraday_setup("TATAMOTORS", closes, highs, lows, vols, or_high=104.0, or_low=99.0, avg_volume=1200.0)
        self.assertIsNotNone(setup)
        self.assertEqual(setup["side"], "BUY")

        sw_closes = [100 + i for i in range(24)] + [126]
        sw_highs = [101 + i for i in range(25)]
        sw_lows = [99 + i for i in range(25)]
        sw_vols = [1000] * 24 + [2500]
        sw_setup = evaluate_swing_setup("TRENT", sw_closes, sw_highs, sw_lows, sw_vols, delivery_pct=55.0, rs_vs_nifty=1.2)
        self.assertIsNotNone(sw_setup)
        self.assertGreater(sw_setup["target_price"], sw_setup["entry_price"])

    def test_03_defined_risk_options_payoff(self):
        legs = [
            OptionLeg("NIFTY24500PE", 24500, "PE", Side.SELL, 120.0, 1, 75),
            OptionLeg("NIFTY24300PE", 24300, "PE", Side.BUY, 60.0, 1, 75),
        ]
        payoff = calculate_defined_risk_payoff(legs)
        self.assertEqual(payoff["max_profit"], 4500.0)
        self.assertEqual(payoff["max_loss"], 10500.0)
        self.assertEqual(payoff["breakeven"], 24440.0)

    def test_04_broker_adapters_and_demo_mode_labelling(self):
        demo = DemoMarketDataProvider()
        self.assertEqual(demo.get_quote("NIFTY").status, DataStatus.SAMPLE)
        self.assertEqual(KotakNeoDataAdapter("").get_quote("NIFTY").status, DataStatus.INVALID)
        self.assertEqual(UpstoxDataAdapter("").get_quote("NIFTY").status, DataStatus.INVALID)
        self.assertEqual(ZerodhaKiteDataAdapter("", "").get_quote("NIFTY").status, DataStatus.INVALID)

    def test_05_api_key_security_validation(self):
        self.assertFalse(is_authorized_api_key(""))
        self.assertFalse(is_authorized_api_key("wrong-key"))
        self.assertTrue(is_authorized_api_key(get_api_secret()))

if __name__ == "__main__":
    unittest.main()
