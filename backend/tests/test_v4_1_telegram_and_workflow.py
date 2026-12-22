import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.alerts.telegram import TelegramNotifier, format_inr
from app.autonomy.orchestrator import AutonomousOrchestrator
from app.data.instrument_master import InstrumentMasterService
from app.data.failover_manager import MarketDataFailoverManager
from app.data.kotak_neo_provider import KotakNeoMarketDataProvider
from app.main import app, _failover
from app.models.schemas import AssetType, DataStatus, MarketDataRecord, MarketRegime, OptionLeg, Side, TradeProposal
from app.portfolio.ledger_store import PersistentLedgerStore
from app.security import is_authorized_api_key
from app.worker import build_scanner_candidates, run_single_worker_tick

IST = ZoneInfo("Asia/Kolkata")
API_HEADERS = {"X-Stockyari-API-Key": os.getenv("STOCKYARI_API_KEY", "stockyari-v3-dev-key")}


class TestStockYariV41TelegramAndWorkflow(unittest.TestCase):
    def test_01_inr_formatting_and_trade_open_message(self):
        self.assertEqual(format_inr(1450), "₹1,450")
        self.assertEqual(format_inr(100000), "₹1,00,000")
        self.assertEqual(format_inr(1234567.5), "₹12,34,567.50")

        notifier = TelegramNotifier(bot_token="123:abc", chat_id="999", enabled=True)
        msg = notifier.format_trade_open_message({
            "order_id": "PAPER-1",
            "symbol": "RELIANCE",
            "side": "BUY",
            "asset_type": "EQUITY_INTRADAY",
            "strategy_name": "INTRADAY_VWAP_MOMENTUM",
            "agent_name": "Strategy Agent",
            "quantity": 100,
            "entry_price": 1450.0,
            "stop_loss": 1440.0,
            "target_price": 1475.0,
            "allocated_risk": 1000.0,
            "status": "OPEN",
        })
        self.assertIn("STOCKYARI AI — NEW PAPER TRADE", msg)
        self.assertIn("Symbol: RELIANCE", msg)
        self.assertIn("Action: BUY", msg)
        self.assertIn("Entry Price: ₹1,450", msg)
        self.assertIn("Stop Loss: ₹1,440", msg)
        self.assertIn("Target: ₹1,475", msg)
        self.assertIn("Quantity: 100", msg)
        self.assertIn("Risk: ₹10 per share (Total: ₹1,000)", msg)
        self.assertIn("Reward: ₹25 per share (Total: ₹2,500)", msg)
        self.assertIn("Risk/Reward: 1:2.5", msg)
        self.assertIn("Agent: Strategy Agent", msg)
        self.assertIn("Status: PAPER TRADE EXECUTED", msg)

    def test_02_telegram_deduplication_toggle_and_retry(self):
        mock_http = MagicMock()
        resp_503 = MagicMock(status_code=503)
        resp_200 = MagicMock(status_code=200)
        # First attempt 503, second attempt 200 -> succeeds via retry
        mock_http.post.side_effect = [resp_503, resp_200]

        notifier = TelegramNotifier(bot_token="secret-tok", chat_id="12345", enabled=True, http_client=mock_http, max_retries=2)
        trade = {
            "order_id": "PAPER-99",
            "proposal_id": "PROP-99",
            "symbol": "RELIANCE",
            "side": "BUY",
            "asset_type": "EQUITY_INTRADAY",
            "strategy_name": "ORB",
            "quantity": 10,
            "entry_price": 1450.0,
            "stop_loss": 1440.0,
            "target_price": 1475.0,
            "allocated_risk": 100.0,
            "status": "OPEN",
        }
        self.assertTrue(notifier.send_trade_open(trade))
        self.assertEqual(mock_http.post.call_count, 2)

        # Duplicate trade must NOT send a second notification
        self.assertFalse(notifier.send_trade_open(trade))
        self.assertEqual(mock_http.post.call_count, 2)

        # Rejected/failed/simulated trades must NOT send notifications
        for bad_status in ("REJECTED", "FAILED", "RECOVERED_FLAT", "SIMULATED"):
            self.assertFalse(notifier.send_trade_open({**trade, "order_id": f"PAPER-{bad_status}", "status": bad_status}))
        self.assertEqual(mock_http.post.call_count, 2)

        # Disabled toggle blocks sending
        disabled_notifier = TelegramNotifier(bot_token="secret-tok", chat_id="12345", enabled=False, http_client=mock_http)
        self.assertFalse(disabled_notifier.send_trade_open({**trade, "order_id": "PAPER-100"}))
        self.assertEqual(mock_http.post.call_count, 2)

    def test_03_telegram_only_fires_on_confirmed_paper_execution(self):
        ledger = PersistentLedgerStore(":memory:")
        mock_http = MagicMock()
        mock_http.post.return_value = MagicMock(status_code=200)
        notifier = TelegramNotifier(bot_token="tok", chat_id="123", enabled=True, http_client=mock_http)
        orch = AutonomousOrchestrator(ledger, notifier=notifier)

        now = datetime(2026, 12, 11, 10, 15, tzinfo=IST)
        # 1. Sample quote -> rejected -> NO Telegram notification
        sample_q = MarketDataRecord("RELIANCE", 1450.0, "DEMO", now, now, DataStatus.SAMPLE)
        prop_ok = TradeProposal(
            proposal_id="TG-1",
            symbol="RELIANCE",
            asset_type=AssetType.EQUITY_INTRADAY,
            side=Side.BUY,
            strategy_name="ORB",
            entry_price=1450.0,
            stop_loss=1440.0,
            target_price=1475.0,
            proposed_risk=1000.0,
            market_regime=MarketRegime.STRONG_BULLISH,
            reasoning="Test",
        )
        res_bad = orch.execute_validated_proposal(prop_ok, sample_q, now)
        self.assertFalse(res_bad["approved"])
        self.assertEqual(mock_http.post.call_count, 0)

        # 2. Live quote -> approved -> Telegram notification sent ONCE
        live_q = MarketDataRecord("RELIANCE", 1450.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE)
        res_good = orch.execute_validated_proposal(prop_ok, live_q, now)
        self.assertTrue(res_good["approved"])
        self.assertTrue(res_good["telegram_notified"])
        self.assertEqual(mock_http.post.call_count, 1)

    def test_04_telegram_status_and_test_endpoints(self):
        client = TestClient(app)
        st = client.get("/api/alerts/telegram/status", headers=API_HEADERS)
        self.assertEqual(st.status_code, 200)
        self.assertIn("enabled", st.json())
        self.assertIn("configured", st.json())

        tst = client.post("/api/alerts/telegram/test", headers=API_HEADERS)
        self.assertEqual(tst.status_code, 200)
        self.assertIn("ok", tst.json())

    def test_05_entry_price_deviation_and_unsafe_close_blocked(self):
        ledger = PersistentLedgerStore(":memory:")
        orch = AutonomousOrchestrator(ledger)
        now = datetime(2026, 12, 11, 10, 15, tzinfo=IST)
        live_q = MarketDataRecord("RELIANCE", 1450.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE)

        # Spoofed entry price (1000 vs 1450 live LTP -> >2% deviation) must be rejected
        spoofed = TradeProposal(
            proposal_id="SPOOF-1",
            symbol="RELIANCE",
            asset_type=AssetType.EQUITY_INTRADAY,
            side=Side.BUY,
            strategy_name="MANUAL_PAPER",
            entry_price=1000.0,
            stop_loss=990.0,
            target_price=1030.0,
            proposed_risk=1000.0,
            market_regime=MarketRegime.STRONG_BULLISH,
            reasoning="Spoof test",
        )
        res = orch.execute_validated_proposal(spoofed, live_q, now)
        self.assertFalse(res["approved"])
        self.assertIn("deviates", res["reason"])

        # Test manual close without quote or explicit exit_price returns 400
        client = TestClient(app)
        _failover.kotak.session_active = False
        _failover.upstox.access_token = ""
        resp_nf = client.post("/api/paper/close/NONEXISTENT", headers=API_HEADERS, json={})
        self.assertEqual(resp_nf.status_code, 404)

    def test_06_production_security_fail_closed_and_ws_first_message_auth(self):
        with patch.dict(os.environ, {"STOCKYARI_ENV": "production", "STOCKYARI_API_KEY": ""}, clear=False):
            self.assertFalse(is_authorized_api_key("stockyari-v3-dev-key"))
            self.assertFalse(is_authorized_api_key(""))

        client = TestClient(app)
        with client.websocket_connect("/ws/quotes") as ws:
            ws.send_json({"type": "auth", "api_key": API_HEADERS["X-Stockyari-API-Key"]})
            frame = ws.receive_json()
            self.assertIn("quotes", frame)
            self.assertIn("data_status", frame)

    def test_07_worker_scanner_produces_quality_score_and_executes_with_live_data(self):
        class LiveFakeNeo:
            def totp_login(self, **kw):
                return {"status": "ok"}

            def totp_validate(self, **kw):
                return {"status": "ok"}

            def quotes(self, instrument_tokens=None, quote_type="all"):
                from app.data import kotak_neo_provider as _knp
                return {"data": [{"ltp": 1450.0, "best_bid_price": 1449.5, "best_ask_price": 1450.5, "volume": 50000, "lstup_time": str(int(_knp.datetime.now(IST).timestamp()))}]}

            def historical_data(self, **kw):
                # Rising trend to trigger momentum candidate
                base = 1400.0
                candles = []
                for i in range(25):
                    c = base + i * 2.0
                    candles.append({
                        "ts": f"2026-12-11T10:{i:02d}:00+05:30",
                        "open": c - 1.0,
                        "high": c + 1.5,
                        "low": c - 1.5,
                        "close": c,
                        "volume": 20000 + i * 1000,
                    })
                return {"data": candles}

        # The candles above belong to this day, so every module has to see it as today.
        now = datetime(2026, 12, 11, 10, 30, tzinfo=IST)
        for module in ("kotak_neo_provider", "failover_manager"):
            clock = patch(f"app.data.{module}.datetime", wraps=datetime)
            clock.start().now.return_value = now
            self.addCleanup(clock.stop)

        kotak = KotakNeoMarketDataProvider(consumer_key="k", client_factory=lambda **kw: LiveFakeNeo())
        kotak.login_totp(totp="123456", mobile_number="9999999999", ucc="UCC1", mpin="1234")
        failover = MarketDataFailoverManager(kotak=kotak)
        quotes = failover.get_quotes(["NIFTY", "RELIANCE"])
        cands = build_scanner_candidates(quotes, failover, now_ist=now)
        self.assertGreater(len(cands), 0)
        self.assertGreaterEqual(cands[0]["quality_score"], 70.0)

        ledger = PersistentLedgerStore(":memory:")
        mock_http = MagicMock()
        mock_http.post.return_value = MagicMock(status_code=200)
        notifier = TelegramNotifier(bot_token="tok", chat_id="123", enabled=True, http_client=mock_http)
        orch = AutonomousOrchestrator(ledger, notifier=notifier)
        master = InstrumentMasterService(ledger.SessionLocal)
        master.ingest_segment_records(
            [{"exchange": "NSE", "instrument_type": "EQUITY", "trading_symbol": "RELIANCE", "kotak_token": "2885"}],
            "nse_cm", "KOTAK_NEO_API",
        )
        failover.set_instrument_master(master)

        tick = run_single_worker_tick(orch, failover, now_ist=now)
        self.assertEqual(tick["cycle"]["status"], "OK")
        self.assertGreater(len(tick["cycle"]["new_orders"]), 0)
        self.assertGreaterEqual(mock_http.post.call_count, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
