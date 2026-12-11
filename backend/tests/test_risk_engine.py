import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from app.risk.risk_engine import (
    RiskEngine, RiskState, TradeProposal, Bucket, Decision,
)

IST = ZoneInfo("Asia/Kolkata")


def quote_now(day="2026-12-09", hm=(10, 0)):
    return datetime(2026, 12, 9, hm[0], hm[1], 0, tzinfo=IST)


def proposal(coid, bucket=Bucket.INTRADAY, max_loss=1000.0, hm=(10, 0)):
    ts = quote_now(hm=hm)
    return TradeProposal(
        client_order_id=coid, symbol="RELIANCE", bucket=bucket, qty=10,
        entry_price=2500.0, stop_price=2450.0, max_loss=max_loss,
        quote_ts=ts, data_status="LIVE",
    )


class RiskEngineTests(unittest.TestCase):
    def setUp(self):
        self.state = RiskState(trade_date="2026-12-09")
        self.eng = RiskEngine(self.state)
        self.now = quote_now(hm=(10, 0))

    def test_allows_within_budget(self):
        r = self.eng.can_open(proposal("a", max_loss=1000), now=self.now)
        self.assertEqual(r.decision, Decision.ALLOW)
        self.assertEqual(self.eng.daily_used, 1000)

    def test_warning_at_2400(self):
        self.eng.can_open(proposal("a", max_loss=2400), now=self.now)
        r = self.eng.can_open(proposal("b", max_loss=1), now=self.now)
        self.assertTrue(r.warning)

    def test_rejects_over_budget(self):
        self.eng.can_open(proposal("a", max_loss=2500), now=self.now)
        r = self.eng.can_open(proposal("b", max_loss=1000), now=self.now)
        self.assertEqual(r.decision, Decision.REJECT)

    def test_profit_does_not_replenish(self):
        self.eng.can_open(proposal("a", max_loss=1500), now=self.now)
        self.eng.on_close("a", Bucket.INTRADAY, realized_pnl=+800)  # profit
        # reserved released, but realized_loss unchanged; used back to 0
        self.assertEqual(self.eng.daily_used, 0)
        # a fresh 3000 trade is allowed (profit did not add headroom beyond base)
        r = self.eng.can_open(proposal("b", max_loss=3000), now=self.now)
        self.assertEqual(r.decision, Decision.ALLOW)

    def test_loss_lock_at_3000(self):
        self.eng.can_open(proposal("a", max_loss=3000), now=self.now)
        self.eng.on_close("a", Bucket.INTRADAY, realized_pnl=-3000)
        self.assertTrue(self.state.locked)
        r = self.eng.can_open(proposal("b", max_loss=100), now=self.now)
        self.assertEqual(r.decision, Decision.REJECT)
        self.assertIn("loss lock", r.reason.lower())

    def test_no_new_entry_after_1450(self):
        late = datetime(2026, 12, 9, 14, 51, tzinfo=IST)
        p = proposal("a", hm=(14, 51))
        r = self.eng.can_open(p, now=late)
        self.assertEqual(r.decision, Decision.REJECT)

    def test_square_off_flag_after_1500(self):
        self.assertTrue(self.eng.must_square_off(
            now=datetime(2026, 12, 9, 15, 1, tzinfo=IST)))

    def test_swing_separate_and_capped(self):
        # swing uses its own bucket, does not touch daily budget
        r = self.eng.can_open(proposal("s1", Bucket.SWING, 3000), now=self.now)
        self.assertEqual(r.decision, Decision.ALLOW)
        self.assertEqual(self.eng.daily_used, 0)
        # per-trade cap enforced
        r2 = self.eng.can_open(proposal("s2", Bucket.SWING, 3001), now=self.now)
        self.assertEqual(r2.decision, Decision.REJECT)

    def test_duplicate_rejected(self):
        self.eng.can_open(proposal("dup", max_loss=500), now=self.now)
        r = self.eng.can_open(proposal("dup", max_loss=500), now=self.now)
        self.assertEqual(r.decision, Decision.REJECT)
        self.assertIn("duplicate", r.reason.lower())

    def test_stale_quote_rejected(self):
        p = proposal("a", max_loss=500, hm=(9, 59))  # quote 60s+ old
        later = datetime(2026, 12, 9, 10, 1, tzinfo=IST)
        r = self.eng.can_open(p, now=later)
        self.assertEqual(r.decision, Decision.REJECT)
        self.assertIn("stale", r.reason.lower())

    def test_sample_data_blocked(self):
        p = proposal("a", max_loss=500)
        p.data_status = "SAMPLE"
        r = self.eng.can_open(p, now=self.now)
        self.assertEqual(r.decision, Decision.REJECT)


if __name__ == "__main__":
    unittest.main(verbosity=2)
