import os
import tempfile
import time
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.ai.research_agent import evaluate_setup_with_llm
from app.alerts.telegram import TelegramNotifier
from app.autonomy.orchestrator import AutonomousOrchestrator
from app.data.failover_manager import MarketDataFailoverManager
from app.data.kotak_neo_provider import KotakNeoMarketDataProvider
from app.data.upstox_provider import UpstoxMarketDataProvider
from app.main import app, _failover
from app.models.schemas import AssetType, DataStatus, MarketDataRecord, MarketRegime, Side, TradeProposal
from app.portfolio.ledger_store import PersistentLedgerStore
from app.worker import run_eod_pnl_report, run_eod_squareoff, run_post_market_learning, run_single_worker_tick

IST = ZoneInfo("Asia/Kolkata")
API_HEADERS = {"X-Stockyari-API-Key": os.getenv("STOCKYARI_API_KEY", "stockyari-v3-dev-key")}


class FakeNeoClient:
    def __init__(self, should_fail_quotes: bool = False):
        self.should_fail_quotes = should_fail_quotes
        self.place_order_called = False

    def totp_login(self, mobile_number=None, ucc=None, totp=None):
        return {"status": "ok", "token": "mock-kotak-session"}

    def totp_validate(self, mpin=None):
        return {"status": "validated"}

    def quotes(self, instrument_tokens=None, quote_type="all"):
        if self.should_fail_quotes:
            raise RuntimeError("Kotak API 503")
        return {"data": [{"ltp": 1315.5, "best_bid_price": 1315.0, "best_ask_price": 1316.0, "volume": 50000, "lstup_time": str(int(datetime.now(IST).timestamp()))}]}

    def place_order(self, *args, **kwargs):
        self.place_order_called = True
        raise AssertionError("place_order must NEVER be called in PAPER_ONLY mode!")


class TestStockYariV4Integration(unittest.TestCase):
    def test_01_fastapi_health_auth_and_market_routes(self):
        client = TestClient(app)
        h = client.get("/api/health")
        self.assertEqual(h.status_code, 200)
        self.assertEqual(h.json()["version"], "5.0.0")
        self.assertEqual(h.json()["execution_mode"], "PAPER_ONLY")

        # Auth check
        unauth = client.get("/api/trades")
        self.assertEqual(unauth.status_code, 401)

        # Quotes, history, option-chain, scanner
        q = client.get("/api/market/quotes", headers=API_HEADERS)
        self.assertEqual(q.status_code, 200)
        self.assertIn("NIFTY", q.json()["quotes"])

        hist = client.get("/api/market/history/RELIANCE", headers=API_HEADERS)
        self.assertEqual(hist.status_code, 200)
        self.assertIn("ema_9", hist.json()["indicators"])

        oc = client.get("/api/market/option-chain/NIFTY", headers=API_HEADERS)
        self.assertEqual(oc.status_code, 200)
        self.assertIn("pcr_oi", oc.json()["analytics"])

        scan = client.get("/api/scanner/run", headers=API_HEADERS)
        self.assertEqual(scan.status_code, 200)
        # With demo quotes/history, scanner must not generate tradable setups.
        self.assertEqual(scan.json()["setups"], [])

    def test_02_paper_trade_blocked_on_demo_sample_data(self):
        client = TestClient(app)
        # Ensure failover is in DEMO_SAMPLE mode
        _failover.kotak.session_active = False
        _failover.upstox.access_token = ""

        with patch("app.main.is_nse_trading_day", return_value=(True, "TEST_TRADING_DAY")):
            resp = client.post(
                "/api/paper/execute",
                headers=API_HEADERS,
                json={
                    "symbol": "RELIANCE",
                    "asset_type": "EQUITY_INTRADAY",
                    "side": "BUY",
                    "stop_loss": 1290.0,
                    "target_price": 1330.0,
                    "proposed_risk": 1000.0,
                },
            )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("SAMPLE", resp.json()["detail"])

    def test_03_kotak_totp_login_and_upstox_failover(self):
        fake_neo = FakeNeoClient(should_fail_quotes=False)
        kotak = KotakNeoMarketDataProvider(
            consumer_key="test-key",
            client_factory=lambda **kw: fake_neo,
        )
        login_res = kotak.login_totp(totp="123456", mobile_number="9999999999", ucc="UCC1", mpin="1234")
        self.assertTrue(login_res["ok"])
        self.assertFalse(fake_neo.place_order_called)

        mock_http = MagicMock()
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "status": "success",
            "data": {"NSE_EQ:RELIANCE": {"last_price": 1320.0, "volume": 10000, "last_trade_time": str(int(time.time() * 1000)), "depth": {"buy": [{"price": 1319.5}], "sell": [{"price": 1320.5}]}}},
        }
        mock_resp.raise_for_status.return_value = None
        mock_http.get.return_value = mock_resp

        upstox = UpstoxMarketDataProvider(access_token="upstox-live-token", http_client=mock_http)
        failover = MarketDataFailoverManager(kotak=kotak, upstox=upstox)

        # Primary Kotak works
        q1 = failover.get_quote("RELIANCE")
        self.assertEqual(q1.status, DataStatus.LIVE)
        self.assertEqual(q1.source, "KOTAK_NEO_API")
        self.assertEqual(q1.ltp, 1315.5)

        # Now Kotak fails -> automatic failover to Upstox
        fake_neo.should_fail_quotes = True
        q2 = failover.get_quote("RELIANCE")
        self.assertEqual(q2.status, DataStatus.LIVE)
        self.assertEqual(q2.source, "UPSTOX_API")
        self.assertEqual(q2.ltp, 1320.0)
        self.assertGreater(len(failover.failover_events), 0)

    def test_04_sqlite_persistence_restart_recovery_and_trailing_sl(self):
        with tempfile.NamedTemporaryFile(suffix=".db") as tmp:
            ledger1 = PersistentLedgerStore(tmp.name)
            orch1 = AutonomousOrchestrator(ledger1)
            orch1.recover_and_reconcile_on_restart()
            orch1.demo_account.update_config(starting_capital=10_000_000)  # so risk limits, not cash, set the size

            now = datetime(2026, 12, 11, 10, 15, tzinfo=IST)
            live_q = MarketDataRecord("RELIANCE", 1300.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE)

            prop_intra = TradeProposal(
                proposal_id="V4-INTRA-1",
                symbol="RELIANCE",
                asset_type=AssetType.EQUITY_INTRADAY,
                side=Side.BUY,
                strategy_name="INTRADAY_VWAP_MOMENTUM",
                entry_price=1300.0,
                stop_loss=1290.0,
                target_price=1330.0,
                proposed_risk=1000.0,
                market_regime=MarketRegime.STRONG_BULLISH,
                reasoning="V4 test intraday",
            )
            res1 = orch1.execute_validated_proposal(prop_intra, live_q, now)
            self.assertTrue(res1["approved"])

            prop_swing = TradeProposal(
                proposal_id="V4-SWING-1",
                symbol="TCS",
                asset_type=AssetType.EQUITY_SWING,
                side=Side.BUY,
                strategy_name="SWING_EMA_PULLBACK",
                entry_price=4000.0,
                stop_loss=3900.0,
                target_price=4300.0,
                proposed_risk=2000.0,
                market_regime=MarketRegime.STRONG_BULLISH,
                reasoning="V4 test swing",
            )
            live_tcs = MarketDataRecord("TCS", 4000.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE)
            res2 = orch1.execute_validated_proposal(prop_swing, live_tcs, now)
            self.assertTrue(res2["approved"])

            # Simulate restart with brand new instances
            ledger2 = PersistentLedgerStore(tmp.name)
            orch2 = AutonomousOrchestrator(ledger2)
            self.assertTrue(orch2.recover_and_reconcile_on_restart())
            self.assertAlmostEqual(orch2.risk.intraday_options_allocated_risk, 1000.0, places=2)
            self.assertAlmostEqual(orch2.risk.open_swing_risk, 2000.0, places=2)

            # Price moves +1.5R -> trailing SL moves up
            moved_q = MarketDataRecord("RELIANCE", 1315.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE)
            orch2._monitor_open_positions(now, {"RELIANCE": moved_q})
            updated_trade = ledger2.get_trade(res1["order"]["order_id"])
            self.assertGreater(updated_trade["stop_loss"], 1290.0)

            # 15:00 IST square-off closes Intraday but preserves Swing
            eod = datetime(2026, 12, 11, 15, 1, tzinfo=IST)
            self.assertEqual(orch2.force_square_off_intraday({"RELIANCE": moved_q}, now_ist=eod), [])
            moved_q = MarketDataRecord("RELIANCE", 1315.0, "KOTAK_NEO_API", eod, eod, DataStatus.LIVE)
            live_tcs = MarketDataRecord("TCS", 4000.0, "KOTAK_NEO_API", eod, eod, DataStatus.LIVE)
            closed_ids = orch2.force_square_off_intraday({"RELIANCE": moved_q, "TCS": live_tcs}, now_ist=eod)
            self.assertEqual(len(closed_ids), 1)
            remaining_open = ledger2.get_open_trades()
            self.assertEqual(len(remaining_open), 1)
            self.assertEqual(remaining_open[0]["symbol"], "TCS")

    def test_05_worker_cycle_telegram_and_llm_failsafe(self):
        ledger = PersistentLedgerStore(":memory:")
        mock_http = MagicMock()
        mock_http.post.side_effect = RuntimeError("Network timeout")
        notifier = TelegramNotifier(bot_token="tok", chat_id="123", http_client=mock_http)
        self.assertFalse(notifier.send_safe("hello"))  # Swallows exception safely

        llm_res = evaluate_setup_with_llm({"symbol": "RELIANCE"}, gemini_api_key="fake", http_client=mock_http)
        self.assertEqual(llm_res["decision"], "NO_TRADE")

        orch = AutonomousOrchestrator(ledger, notifier=notifier)
        failover = MarketDataFailoverManager()
        tick = run_single_worker_tick(orch, failover, now_ist=datetime(2026, 12, 11, 10, 30, tzinfo=IST))
        self.assertTrue(tick["market_hours"])
        hb = ledger.get_worker_heartbeat()
        self.assertIsNotNone(hb)
        self.assertEqual(hb["status"], "RUNNING")

        run_eod_squareoff(orch, failover, now_ist=datetime(2026, 12, 11, 15, 1, tzinfo=IST))
        run_eod_pnl_report(orch)
        learn = run_post_market_learning(orch)
        self.assertIn("win_rate", learn)


    def test_06_cached_data_preserved_and_blocked_from_new_trades(self):
        fake_neo = FakeNeoClient(should_fail_quotes=False)
        kotak = KotakNeoMarketDataProvider(
            consumer_key="test-key",
            client_factory=lambda **kw: fake_neo,
        )
        kotak.login_totp(totp="123456", mobile_number="9999999999", ucc="UCC1", mpin="1234")
        failover = MarketDataFailoverManager(kotak=kotak)

        # First live fetch caches RELIANCE
        q_live = failover.get_quote("RELIANCE")
        self.assertEqual(q_live.status, DataStatus.LIVE)
        self.assertEqual(q_live.ltp, 1315.5)

        # Now Kotak fails & Upstox is unconfigured -> must return CACHED, never silently DEMO_SAMPLE
        fake_neo.should_fail_quotes = True
        q_cached = failover.get_quote("RELIANCE", allow_demo_preview=True)
        self.assertEqual(q_cached.status, DataStatus.CACHED)
        self.assertEqual(q_cached.source, "KOTAK_NEO_API")
        self.assertEqual(q_cached.ltp, 1315.5)

        # Risk engine must block CACHED data from opening new trades
        ledger = PersistentLedgerStore(":memory:")
        orch = AutonomousOrchestrator(ledger)
        now = datetime(2026, 12, 11, 10, 30, tzinfo=IST)
        prop = TradeProposal(
            proposal_id="V4-CACHED-BLOCK",
            symbol="RELIANCE",
            asset_type=AssetType.EQUITY_INTRADAY,
            side=Side.BUY,
            strategy_name="INTRADAY_VWAP_MOMENTUM",
            entry_price=1315.5,
            stop_loss=1305.0,
            target_price=1335.0,
            proposed_risk=1000.0,
            market_regime=MarketRegime.STRONG_BULLISH,
            reasoning="Should reject CACHED",
        )
        res = orch.execute_validated_proposal(prop, q_cached, now)
        self.assertFalse(res["approved"])
        self.assertIn("CACHED", res["reason"])

    def test_07_websocket_requires_api_key_and_restart_preserves_realized_loss(self):
        client = TestClient(app)
        with self.assertRaises(Exception):
            with client.websocket_connect("/ws/quotes") as ws:
                ws.receive_json()

        with tempfile.NamedTemporaryFile(suffix=".db") as tmp:
            ledger1 = PersistentLedgerStore(tmp.name)
            orch1 = AutonomousOrchestrator(ledger1)
            orch1.recover_and_reconcile_on_restart()
            orch1.demo_account.update_config(starting_capital=10_000_000)  # so risk limits, not cash, set the size
            now = datetime.now(IST).replace(hour=10, minute=15, second=0, microsecond=0)
            live_q = MarketDataRecord("RELIANCE", 1300.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE)
            prop = TradeProposal(
                proposal_id="V4-LOSS-REC-1",
                symbol="RELIANCE",
                asset_type=AssetType.EQUITY_INTRADAY,
                side=Side.BUY,
                strategy_name="INTRADAY_VWAP_MOMENTUM",
                entry_price=1300.0,
                stop_loss=1280.0,
                target_price=1340.0,
                proposed_risk=2000.0,
                market_regime=MarketRegime.STRONG_BULLISH,
                reasoning="Loss recovery test",
            )
            res = orch1.execute_validated_proposal(prop, live_q, now)
            self.assertTrue(res["approved"])
            orch1.close_trade_by_id(res["order"]["order_id"], 1280.0, reason="SL_HIT", now_ist=now)

            # Restart and verify realized loss still consumes daily budget
            ledger2 = PersistentLedgerStore(tmp.name)
            orch2 = AutonomousOrchestrator(ledger2)
            orch2.recover_and_reconcile_on_restart()
            self.assertGreater(orch2.risk.intraday_options_allocated_risk, 1900.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
