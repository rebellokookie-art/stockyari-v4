import os
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.alerts.telegram import TelegramNotifier
from app.autonomy.orchestrator import AutonomousOrchestrator
from app.data.failover_manager import MarketDataFailoverManager
from app.data.nse_calendar import is_nse_trading_day
from app.main import app, _failover
from app.worker import build_scanner_candidates
from app.models.schemas import AssetType, DataStatus, MarketDataRecord, MarketRegime, Side, TradeProposal
from app.portfolio.ledger_store import PersistentLedgerStore
from app.strategies.options_engine import generate_options_candidates, validate_option_chain_payload
from app.worker import run_eod_squareoff, run_single_worker_tick, _generate_totp_code, _login_kotak_from_environment

IST = ZoneInfo("Asia/Kolkata")
API_HEADERS = {"X-Stockyari-API-Key": os.getenv("STOCKYARI_API_KEY", "stockyari-v3-dev-key")}


def _make_valid_live_chain(spot: float = 24500.0, expiry: str = "2026-12-17", lot_size: int = 75):
    return {
        "symbol": "NIFTY",
        "data_status": "LIVE",
        "provider": "KOTAK_NEO_API",
        "spot": spot,
        "expiry": expiry,
        "lot_size": lot_size,
        "chain": [
            {"strike": 24450, "lot_size": lot_size, "expiry": expiry, "ce_ltp": 180.0, "pe_ltp": 70.0, "ce_oi": 150000, "pe_oi": 220000, "ce_iv": 13.5, "pe_iv": 14.0},
            {"strike": 24500, "lot_size": lot_size, "expiry": expiry, "ce_ltp": 135.0, "pe_ltp": 100.0, "ce_oi": 250000, "pe_oi": 260000, "ce_iv": 13.8, "pe_iv": 14.2},
            {"strike": 24550, "lot_size": lot_size, "expiry": expiry, "ce_ltp": 110.0, "pe_ltp": 140.0, "ce_oi": 310000, "pe_oi": 180000, "ce_iv": 14.0, "pe_iv": 14.5},
        ],
    }


class TestStockYariV41RemainingWork(unittest.TestCase):
    def test_01_options_engine_validates_live_chain_and_blocks_bad_data(self):
        now = datetime(2026, 12, 11, 10, 15, tzinfo=IST)
        live_oc = _make_valid_live_chain()
        cands = generate_options_candidates("NIFTY", live_oc, MarketRegime.STRONG_BULLISH, now, remaining_daily_budget=3000.0)
        self.assertEqual(len(cands), 1)
        c = cands[0]
        self.assertEqual(c["asset_type"], AssetType.OPTIONS)
        self.assertEqual(c["lot_size"], 75)
        self.assertLessEqual(c["max_theoretical_loss"], 3000.0)
        self.assertEqual(len(c["option_legs"]), 2)

        # Sample / Cached / Expired / Missing lot_size must all be rejected (no trade generated)
        self.assertEqual(generate_options_candidates("NIFTY", {**live_oc, "data_status": "DEMO_SAMPLE"}, MarketRegime.STRONG_BULLISH, now), [])
        self.assertEqual(generate_options_candidates("NIFTY", {**live_oc, "data_status": "CACHED"}, MarketRegime.STRONG_BULLISH, now), [])
        self.assertEqual(generate_options_candidates("NIFTY", _make_valid_live_chain(expiry="2020-01-01"), MarketRegime.STRONG_BULLISH, now), [])
        no_lot = {**live_oc, "lot_size": 0, "chain": [{**r, "lot_size": 0} for r in live_oc["chain"]]}
        self.assertEqual(generate_options_candidates("NIFTY", no_lot, MarketRegime.STRONG_BULLISH, now), [])

    def test_02_all_7_telegram_alerts_and_persistent_dedup_across_restart(self):
        with tempfile.NamedTemporaryFile(suffix=".db") as tmp:
            ledger1 = PersistentLedgerStore(tmp.name)
            mock_http = MagicMock()
            mock_http.post.return_value = MagicMock(status_code=200)
            notifier1 = TelegramNotifier(bot_token="tok", chat_id="123", enabled=True, http_client=mock_http, ledger=ledger1)

            trade = {
                "order_id": "PAPER-700",
                "proposal_id": "PROP-700",
                "symbol": "RELIANCE",
                "side": "BUY",
                "asset_type": "EQUITY_INTRADAY",
                "strategy_name": "ORB",
                "quantity": 100,
                "entry_price": 1450.0,
                "stop_loss": 1440.0,
                "target_price": 1475.0,
                "allocated_risk": 1000.0,
                "status": "OPEN",
                "exit_price": 1475.0,
                "charges": 35.0,
                "net_pnl": 2465.0,
            }
            self.assertTrue(notifier1.send_trade_open(trade))
            self.assertTrue(notifier1.send_trailing_sl_update(trade, 1440.0, 1455.0))
            self.assertTrue(notifier1.send_target_hit({**trade, "status": "TARGET_HIT"}))
            self.assertTrue(notifier1.send_stop_loss_hit({**trade, "order_id": "PAPER-701", "status": "STOP_LOSS_HIT", "net_pnl": -1000.0}))
            self.assertTrue(notifier1.send_daily_risk_warning(2450.0, "2026-12-11"))
            self.assertTrue(notifier1.send_daily_loss_lock(3000.0, "2026-12-11"))
            self.assertTrue(notifier1.send_eod_squareoff_summary(2, 1, {"realized_net_pnl": 1500.0, "current_equity": 101500.0}, "2026-12-11"))
            self.assertEqual(mock_http.post.call_count, 7)

            # Simulate restart with fresh ledger2 & notifier2 -> duplicate send_trade_open MUST be blocked by DB!
            ledger2 = PersistentLedgerStore(tmp.name)
            notifier2 = TelegramNotifier(bot_token="tok", chat_id="123", enabled=True, http_client=mock_http, ledger=ledger2)
            self.assertFalse(notifier2.send_trade_open(trade))
            self.assertEqual(mock_http.post.call_count, 7)

            logs = ledger2.get_telegram_delivery_logs()
            self.assertEqual(len(logs), 7)
            self.assertTrue(all(l["status"] == "SENT" for l in logs))

        client = TestClient(app)
        resp = client.get("/api/alerts/telegram/logs", headers=API_HEADERS)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("logs", resp.json())

    def test_03_nse_calendar_blocks_weekends_holidays_and_unverified_years(self):
        # Friday 2026-12-11 -> valid trading day
        ok_fri, _ = is_nse_trading_day(datetime(2026, 12, 11, 10, 0, tzinfo=IST))
        self.assertTrue(ok_fri)
        # Saturday 2026-12-12 -> weekend blocked
        ok_sat, r_sat = is_nse_trading_day(datetime(2026, 12, 12, 10, 0, tzinfo=IST))
        self.assertFalse(ok_sat)
        self.assertIn("Weekend", r_sat)
        # Christmas 2026-12-25 -> holiday blocked
        ok_xmas, r_xmas = is_nse_trading_day(datetime(2026, 12, 25, 10, 0, tzinfo=IST))
        self.assertFalse(ok_xmas)
        self.assertIn("Christmas", r_xmas)
        # Unverified year 2030 -> fail-safe blocked
        ok_2030, r_2030 = is_nse_trading_day(datetime(2030, 6, 14, 10, 0, tzinfo=IST))
        self.assertFalse(ok_2030)
        self.assertIn("Unverified", r_2030)

        # Worker tick on holiday blocks entries
        ledger = PersistentLedgerStore(":memory:")
        orch = AutonomousOrchestrator(ledger)
        failover = MarketDataFailoverManager()
        tick = run_single_worker_tick(orch, failover, now_ist=datetime(2026, 12, 25, 10, 30, tzinfo=IST))
        self.assertFalse(tick["trading_day"])
        self.assertEqual(tick["cycle"]["new_orders"], [])

    def test_04_squareoff_blocks_unsafe_entry_price_fallback(self):
        ledger = PersistentLedgerStore(":memory:")
        orch = AutonomousOrchestrator(ledger)
        now = datetime(2026, 12, 11, 10, 15, tzinfo=IST)
        live_q = MarketDataRecord("RELIANCE", 1450.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE)
        prop = TradeProposal(
            proposal_id="SQ-SAFE-1",
            symbol="RELIANCE",
            asset_type=AssetType.EQUITY_INTRADAY,
            side=Side.BUY,
            strategy_name="ORB",
            entry_price=1450.0,
            stop_loss=1440.0,
            target_price=1475.0,
            proposed_risk=1000.0,
            market_regime=MarketRegime.STRONG_BULLISH,
            reasoning="Square-off safety test",
        )
        res = orch.execute_validated_proposal(prop, live_q, now)
        self.assertTrue(res["approved"])

        # Force square-off with NO valid quotes -> must NOT close at entry_price!
        closed = orch.force_square_off_intraday({}, now_ist=datetime(2026, 12, 11, 15, 1, tzinfo=IST))
        self.assertEqual(closed, [])
        self.assertEqual(len(ledger.get_open_trades()), 1)

    def test_05_ai_failsafe_blocks_cycle_on_configured_provider_failure(self):
        ledger = PersistentLedgerStore(":memory:")
        orch = AutonomousOrchestrator(ledger)
        now = datetime(2026, 12, 11, 10, 15, tzinfo=IST)
        quotes = {"RELIANCE": MarketDataRecord("RELIANCE", 1450.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE)}
        candidates = [{
            "proposal_id": "AI-FS-1",
            "symbol": "RELIANCE",
            "asset_type": AssetType.EQUITY_INTRADAY,
            "side": Side.BUY,
            "strategy_name": "ORB",
            "entry_price": 1450.0,
            "stop_loss": 1440.0,
            "target_price": 1475.0,
            "quality_score": 85.0,
            "reasoning": "Test",
        }]

        # Configured Gemini key + LLM failure -> must BLOCK all new entries for that cycle
        with patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}, clear=False):
            with patch("app.autonomy.orchestrator.evaluate_setup_with_llm", return_value={
                "decision": "NO_TRADE",
                "risk_flags": ["LLM_ERROR_FAIL_SAFE"],
                "reasoning": "Timeout",
            }):
                res = orch.run_cycle(now, quotes, candidates, vix=14.0)
                self.assertEqual(res["status"], "BLOCKED")
                self.assertEqual(res["new_orders"], [])

        # Valid NO_TRADE vetoes the candidate
        with patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}, clear=False):
            with patch("app.autonomy.orchestrator.evaluate_setup_with_llm", return_value={
                "decision": "NO_TRADE",
                "risk_flags": [],
                "reasoning": "Bearish divergence",
            }):
                res2 = orch.run_cycle(now, quotes, candidates, vix=14.0)
                self.assertEqual(res2["status"], "OK")
                self.assertEqual(res2["new_orders"], [])


    def test_06_demo_history_never_creates_ui_or_worker_trade_setups(self):
        now = datetime(2026, 12, 11, 10, 15, tzinfo=IST)
        live_quote = MarketDataRecord("RELIANCE", 1450.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE)
        demo_candles = [
            {"ts": f"2026-12-11T09:{i:02d}:00+05:30", "open": 1400.0 + i, "high": 1402.0 + i,
             "low": 1399.0 + i, "close": 1401.0 + i, "volume": 25000 + i * 100}
            for i in range(30)
        ]

        class DemoHistoryFailover:
            def get_historical_candles(self, *args, **kwargs):
                return {"data_status": "DEMO_SAMPLE", "provider": "DEMO_MODE_SIMULATOR", "candles": demo_candles}
            def get_option_chain(self, *args, **kwargs):
                return {"data_status": "DEMO_SAMPLE", "chain": []}

        worker_candidates = build_scanner_candidates({"RELIANCE": live_quote}, DemoHistoryFailover(), now_ist=now)
        self.assertEqual(worker_candidates, [])

        client = TestClient(app)
        with patch("app.main._failover.get_quotes", return_value={"RELIANCE": live_quote}), patch("app.main._failover.get_historical_candles", return_value={"data_status": "DEMO_SAMPLE", "candles": demo_candles}):
            response = client.get("/api/scanner/run", headers=API_HEADERS)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["setups"], [])

    def test_07_paper_spread_rejects_demo_or_cached_option_chain(self):
        now = datetime(2026, 12, 11, 10, 15, tzinfo=IST)
        live_quote = MarketDataRecord("NIFTY", 24500.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE)
        demo_chain = {
            "symbol": "NIFTY", "data_status": "DEMO_SAMPLE", "provider": "DEMO_MODE_SIMULATOR",
            "lot_size": 75,
            "chain": [
                {"strike": 24500, "lot_size": 75, "ce_ltp": 135.0, "pe_ltp": 100.0},
                {"strike": 24550, "lot_size": 75, "ce_ltp": 110.0, "pe_ltp": 140.0},
            ],
        }
        client = TestClient(app)
        payload = {
            "symbol": "NIFTY", "long_strike": 24500, "short_strike": 24550,
            "long_premium": 135.0, "short_premium": 110.0, "lots": 1, "option_type": "CE",
        }
        with patch("app.main._failover.get_quote", return_value=live_quote), patch("app.main._failover.get_option_chain", return_value=demo_chain):
            response = client.post("/api/paper/execute-spread", headers=API_HEADERS, json=payload)
        self.assertEqual(response.status_code, 400)
        self.assertIn("LIVE/DELAYED option chain", response.json()["detail"])


    def test_08_worker_totp_generation_and_kotak_env_login(self):
        # RFC 6238 SHA1 test vector: 6-digit truncation at t=59 seconds.
        self.assertEqual(_generate_totp_code("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", timestamp=59), "287082")
        provider = MagicMock()
        provider.is_healthy.return_value = False
        provider.is_configured.return_value = True
        provider.login_totp.return_value = {"ok": True}
        with patch.dict(os.environ, {"KOTAK_TOTP_SECRET": "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"}, clear=False):
            self.assertTrue(_login_kotak_from_environment(provider, force=True, timestamp=59))
        provider.login_totp.assert_called_once_with(totp="287082")

    def test_09_sample_or_stale_quotes_never_trigger_position_exit(self):
        ledger = PersistentLedgerStore(":memory:")
        orch = AutonomousOrchestrator(ledger)
        now = datetime(2026, 12, 11, 10, 15, tzinfo=IST)
        live_quote = MarketDataRecord("RELIANCE", 1450.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE)
        proposal = TradeProposal(
            proposal_id="NO-SAMPLE-EXIT",
            symbol="RELIANCE",
            asset_type=AssetType.EQUITY_INTRADAY,
            side=Side.BUY,
            strategy_name="ORB",
            entry_price=1450.0,
            stop_loss=1440.0,
            target_price=1475.0,
            proposed_risk=1000.0,
            market_regime=MarketRegime.STRONG_BULLISH,
            reasoning="Exit data-quality regression",
        )
        opened = orch.execute_validated_proposal(proposal, live_quote, now)
        self.assertTrue(opened["approved"])

        sample_quote = MarketDataRecord("RELIANCE", 2000.0, "DEMO", now, now, DataStatus.SAMPLE)
        cycle = orch.run_cycle(now + timedelta(minutes=1), {"RELIANCE": sample_quote}, [])
        self.assertEqual(cycle["exits"], [])
        self.assertEqual(len(ledger.get_open_trades()), 1)

        stale_cached = MarketDataRecord(
            "RELIANCE", 2000.0, "KOTAK_NEO_API",
            now - timedelta(minutes=5), now, DataStatus.CACHED
        )
        closed = orch.force_square_off_intraday(
            {"RELIANCE": stale_cached},
            now_ist=datetime(2026, 12, 11, 15, 1, tzinfo=IST),
        )
        self.assertEqual(closed, [])
        self.assertEqual(len(ledger.get_open_trades()), 1)

    def test_10_autonomous_cycle_blocks_when_live_vix_is_missing(self):
        ledger = PersistentLedgerStore(":memory:")
        orch = AutonomousOrchestrator(ledger)
        now = datetime(2026, 12, 11, 10, 15, tzinfo=IST)
        quote = MarketDataRecord("RELIANCE", 1450.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE)
        candidate = {
            "proposal_id": "NO-VIX-ENTRY",
            "symbol": "RELIANCE",
            "asset_type": AssetType.EQUITY_INTRADAY,
            "side": Side.BUY,
            "strategy_name": "ORB",
            "entry_price": 1450.0,
            "stop_loss": 1440.0,
            "target_price": 1475.0,
            "quality_score": 90.0,
            "reasoning": "Must require live VIX",
        }
        result = orch.run_cycle(now, {"RELIANCE": quote}, [candidate])
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["new_orders"], [])

    def test_11_autonomous_swing_scanner_never_fabricates_delivery_metrics(self):
        now = datetime(2026, 12, 11, 10, 15, tzinfo=IST)
        quote = MarketDataRecord("RELIANCE", 100.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE)
        flat_candles = [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 10000}
            for _ in range(60)
        ]

        class LiveOhlcWithoutDelivery:
            def get_historical_candles(self, *args, **kwargs):
                return {"data_status": "LIVE", "candles": flat_candles}
            def get_option_chain(self, *args, **kwargs):
                return {"data_status": "DEMO_SAMPLE", "chain": []}

        with patch("app.worker.evaluate_intraday_setup", return_value=None), patch("app.worker.evaluate_swing_setup") as swing_eval:
            candidates = build_scanner_candidates({"RELIANCE": quote}, LiveOhlcWithoutDelivery(), now_ist=now)
        self.assertEqual(candidates, [])
        swing_eval.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
