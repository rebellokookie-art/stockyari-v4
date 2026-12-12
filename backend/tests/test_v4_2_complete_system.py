import os
import unittest
from unittest.mock import MagicMock, patch
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.alerts.telegram import TelegramNotifier
from app.autonomy.orchestrator import AutonomousOrchestrator
from app.data.failover_manager import MarketDataFailoverManager
from app.data.kotak_neo_provider import KotakNeoMarketDataProvider
from app.main import app, _failover, _orchestrator
from app.models.schemas import AssetType, DataStatus, MarketDataRecord, MarketRegime, OptionLeg, Side, TradeProposal
from app.portfolio.ledger_store import PersistentLedgerStore
from app.strategies.intraday import IntradayAgent
from app.strategies.options_engine import OptionsAgent, price_option_legs_from_chain
from app.strategies.scanner_agent import StockScannerAgent
from app.strategies.swing import SwingTradingAgent

IST = ZoneInfo("Asia/Kolkata")


class _MockNeoClient:
    def __init__(self, **kwargs):
        self.calls = []

    def totp_login(self, **kwargs):
        self.calls.append(("totp_login", kwargs))
        return {"data": {"token": "tok"}}

    def totp_validate(self, **kwargs):
        self.calls.append(("totp_validate", kwargs))
        return {"data": {"sid": "sid"}}

    def quotes(self, instrument_tokens=None, quote_type=None):
        self.calls.append(("quotes", instrument_tokens))
        return {"data": [{"ltp": 2505.0, "best_bid_price": 2504.5, "best_ask_price": 2505.5, "volume": 120000}]}

    def historical_data(self, neosymbol, interval, from_date, to_date):
        self.calls.append(("historical_data", neosymbol, interval))
        return {"data": [{"ts": "2026-12-11T09:15:00+05:30", "open": 2480.0, "high": 2510.0, "low": 2475.0, "close": 2505.0, "volume": 50000}]}

    def expiries(self, exchange, underlying, instrument_type=None):
        self.calls.append(("expiries", exchange, underlying))
        return {"data": ["2026-12-17", "2026-12-24"]}

    def option_chain(self, exchange, underlying, expiry=None, instrument_type=None, count=None):
        self.calls.append(("option_chain", exchange, underlying, expiry))
        return {"data": [{"strike": 24500, "ce_ltp": 140.0, "pe_ltp": 110.0, "ce_oi": 100000, "pe_oi": 120000, "ce_iv": 13.5, "pe_iv": 14.0, "lot_size": 75, "expiry": "2026-12-17"}]}

    def limits(self):
        self.calls.append(("limits",))
        return {"Net": "250000.0"}


class TestStockYariV42CompleteSystem(unittest.TestCase):
    def test_01_kotak_sdk_signatures_limits_and_ws_ticks(self):
        mock_client = _MockNeoClient()
        kotak = KotakNeoMarketDataProvider(consumer_key="ck-test", client_factory=lambda **kw: mock_client)
        res = kotak.login_totp(totp="123456", mobile_number="+919999999999", ucc="UCC1", mpin="1234")
        self.assertTrue(res["ok"])

        hist = kotak.get_historical_candles("RELIANCE", interval="15m", days=5)
        self.assertIsNotNone(hist)
        self.assertIn(("historical_data", "nse_cm|2885", "15min"), mock_client.calls)

        exps = kotak.get_expiries("NIFTY")
        self.assertEqual(exps, ["2026-12-17", "2026-12-24"])

        oc = kotak.get_option_chain("NIFTY", expiry="2026-12-17")
        self.assertIsNotNone(oc)
        self.assertIn(("option_chain", "nse_fo", "NIFTY", "2026-12-17"), mock_client.calls)

        bal = kotak.get_account_limits()
        self.assertIsNotNone(bal)
        self.assertFalse(bal["is_simulated"])
        self.assertEqual(bal["available_capital"], 250000.0)

        ws_rec = kotak.update_from_ws_tick("INDIAVIX", {"ltp": 14.2})
        self.assertIsNotNone(ws_rec)
        self.assertEqual(ws_rec.symbol, "INDIAVIX")
        self.assertEqual(ws_rec.status, DataStatus.LIVE)
        self.assertFalse(any(c[0] == "place_order" for c in mock_client.calls))

    def test_02_four_independent_strategy_agents(self):
        now = datetime(2026, 12, 11, 10, 30, tzinfo=IST)
        q = MarketDataRecord("RELIANCE", 1350.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE, bid=1349.8, ask=1350.2, volume=500000)

        candles = [
            {"open": 1300.0 + i * 1.5, "high": 1302.0 + i * 1.5, "low": 1298.0 + i * 1.5, "close": 1301.0 + i * 1.5, "volume": 10000}
            for i in range(25)
        ]
        candles[-1] = {"open": 1335.0, "high": 1352.0, "low": 1334.0, "close": 1350.0, "volume": 35000}

        # 1. Stock Scanner Agent
        scanner = StockScannerAgent()
        alerts = scanner.scan({"RELIANCE": q}, {"RELIANCE": {"data_status": "LIVE", "candles": candles}})
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["agent_name"], "Stock Scanner Agent")
        self.assertIn("BREAKOUT", alerts[0]["signal_tags"])
        self.assertIn("VOLUME_SPIKE", alerts[0]["signal_tags"])

        # 2. Intraday Agent
        intraday = IntradayAgent()
        int_sig = intraday.analyze_symbol("RELIANCE", q, candles, now_ist=now)
        self.assertIsNotNone(int_sig)
        self.assertEqual(int_sig["agent_name"], "Intraday Agent")
        self.assertEqual(int_sig["timeframe"], "15m")

        # 3. Swing Trading Agent
        sw_candles = [
            {"open": 1200.0 + i * 4.0, "high": 1205.0 + i * 4.0, "low": 1195.0 + i * 4.0, "close": 1202.0 + i * 4.0, "volume": 100000, "delivery_pct": 54.0}
            for i in range(25)
        ]
        sw_candles[-1]["volume"] = 250000
        nifty_closes = [24000.0 + i * 10.0 for i in range(25)]
        swing = SwingTradingAgent()
        sw_sig = swing.analyze_symbol("RELIANCE", q, sw_candles, nifty_closes, now_ist=now)
        self.assertIsNotNone(sw_sig)
        self.assertEqual(sw_sig["agent_name"], "Swing Trading Agent")
        self.assertEqual(sw_sig["timeframe"], "1D")

        # 4. Options Agent
        raw_chain = {
            "symbol": "NIFTY",
            "spot": 24500.0,
            "expiry": "2026-12-17",
            "lot_size": 75,
            "data_status": "LIVE",
            "chain": [
                {"strike": 24450, "ce_ltp": 190.0, "pe_ltp": 90.0, "ce_oi": 150000, "pe_oi": 180000, "ce_iv": 13.0, "pe_iv": 13.5},
                {"strike": 24500, "ce_ltp": 150.0, "pe_ltp": 120.0, "ce_oi": 220000, "pe_oi": 240000, "ce_iv": 13.2, "pe_iv": 13.8},
                {"strike": 24550, "ce_ltp": 125.0, "pe_ltp": 155.0, "ce_oi": 260000, "pe_oi": 160000, "ce_iv": 13.4, "pe_iv": 14.0},
            ],
        }
        opt_agent = OptionsAgent()
        opt_cands = opt_agent.analyze_chain("NIFTY", raw_chain, MarketRegime.STRONG_BULLISH, now, remaining_daily_budget=3000.0)
        self.assertEqual(len(opt_cands), 1)
        self.assertEqual(opt_cands[0]["agent_name"], "Options Agent")
        self.assertEqual(opt_cands[0]["timeframe"], "OPTIONS_CHAIN")

    def test_03_options_leg_level_mtm_and_safe_exit_when_verified(self):
        now = datetime(2026, 12, 11, 11, 0, tzinfo=IST)
        ledger = PersistentLedgerStore(":memory:")
        orch = AutonomousOrchestrator(ledger)
        orch.control.options_execution_verified = True

        spot_q = MarketDataRecord("NIFTY", 24500.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE)
        legs = [
            OptionLeg("NIFTY24500CE", 24500.0, "CE", Side.BUY, 150.0, 1, 75),
            OptionLeg("NIFTY24550CE", 24550.0, "CE", Side.SELL, 125.0, 1, 75),
        ]
        prop = TradeProposal(
            proposal_id="OPT-VERIFIED-1",
            symbol="NIFTY",
            asset_type=AssetType.OPTIONS,
            side=Side.BUY,
            strategy_name="OPTIONS_BULL_CALL_SPREAD",
            entry_price=25.0,
            stop_loss=12.5,
            target_price=42.0,
            proposed_risk=1875.0,
            market_regime=MarketRegime.STRONG_BULLISH,
            reasoning="Verified defined-risk spread",
            option_legs=legs,
            max_theoretical_loss=1875.0,
            lot_size=75,
            agent_name="Options Agent",
            timeframe="OPTIONS_CHAIN",
        )
        res = orch.execute_validated_proposal(prop, spot_q, now)
        self.assertTrue(res["approved"])
        self.assertEqual(res["order"]["agent_name"], "Options Agent")
        self.assertEqual(len(res["order"]["option_legs"]), 2)

        # Live option chain moves in favor -> spread value rises from 25 to 45 -> TARGET_HIT
        live_chain_target = {
            "data_status": "LIVE",
            "chain": [
                {"strike": 24500.0, "ce_ltp": 195.0, "pe_ltp": 80.0},
                {"strike": 24550.0, "ce_ltp": 150.0, "pe_ltp": 110.0},
            ],
        }
        ok, _msg, _marks, mtm, net_val = price_option_legs_from_chain(res["order"]["option_legs"], live_chain_target)
        self.assertTrue(ok)
        self.assertEqual(net_val, 45.0)
        self.assertEqual(mtm, 1500.0)  # (45 - 25) * 75 = 1500

        exits = orch._monitor_open_positions(now, {"NIFTY": spot_q}, option_chains={"NIFTY": live_chain_target})
        self.assertEqual(len(exits), 1)
        self.assertIn("TARGET_HIT", exits[0])
        closed = ledger.get_trade(res["order"]["order_id"])
        self.assertEqual(closed["status"], "TARGET_HIT")
        self.assertGreater(closed["net_pnl"], 1300.0)

    def test_04_central_supervisor_tracking_and_telegram_alerts(self):
        now = datetime(2026, 12, 11, 10, 45, tzinfo=IST)
        ledger = PersistentLedgerStore(":memory:")
        mock_http = MagicMock()
        mock_http.post.return_value = MagicMock(status_code=200)
        notifier = TelegramNotifier(bot_token="123:abc", chat_id="999", enabled=True, http_client=mock_http, ledger=ledger)
        orch = AutonomousOrchestrator(ledger, notifier=notifier)

        orch.supervisor.record_agent_error("Intraday Agent", "Timeout", now)
        orch.supervisor.record_stale_data("Swing Trading Agent", "Stale > 15s", now)
        orch.supervisor.record_missed_cycle("Options Agent", "Chain empty", now)
        orch.supervisor.record_agent_run("Intraday Agent", now, signals_count=2, trades_opened=1)

        snap = orch.supervisor.get_snapshot()
        self.assertEqual(snap["agents"]["Intraday Agent"]["status"], "ACTIVE")
        self.assertEqual(snap["agents"]["Intraday Agent"]["recovered_count"], 1)
        self.assertEqual(snap["agents"]["Swing Trading Agent"]["stale_data_count"], 1)
        self.assertEqual(snap["agents"]["Options Agent"]["missed_cycles"], 1)

        # Test all new Telegram alert types
        self.assertTrue(notifier.send_opportunity_alert({
            "agent_name": "Stock Scanner Agent",
            "symbol": "TRENT",
            "side": "BUY",
            "entry_price": 6850.0,
            "stop_loss": 6780.0,
            "target_price": 7000.0,
            "quality_score": 88.5,
            "suggested_strategy": "SCANNER_BREAKOUT",
            "reasoning": "Breakout + RVOL 2.1x",
            "ts": now.isoformat(),
        }))
        self.assertTrue(notifier.send_system_failure_alert("KOTAK_NEO", "Auth expired", dedup_bucket="2026-12-11-10"))
        self.assertTrue(notifier.send_daily_performance_report({"current_equity": 101200, "realized_net_pnl": 1200, "unrealized_pnl": 0, "win_rate": 100, "closed_count": 1}, snap["agents"], "2026-12-11"))
        logs = ledger.get_telegram_delivery_logs(10)
        event_types = {l["event_type"] for l in logs}
        self.assertIn("OPPORTUNITY_ALERT", event_types)
        self.assertIn("SYSTEM_FAILURE", event_types)
        self.assertIn("DAILY_PERFORMANCE_REPORT", event_types)

    def test_05_supervisor_and_balance_api_endpoints(self):
        with patch.dict(os.environ, {"STOCKYARI_ENV": "development", "STOCKYARI_API_KEY": "test-key-v42"}):
            client = TestClient(app)
            headers = {"X-Stockyari-API-Key": "test-key-v42"}
            resp_sup = client.get("/api/supervisor/status", headers=headers)
            self.assertEqual(resp_sup.status_code, 200)
            data = resp_sup.json()
            self.assertIn("Stock Scanner Agent", data["agents"])
            self.assertIn("Intraday Agent", data["agents"])
            self.assertIn("Swing Trading Agent", data["agents"])
            self.assertIn("Options Agent", data["agents"])

            resp_sum = client.get("/api/portfolio/summary", headers=headers)
            self.assertEqual(resp_sum.status_code, 200)
            s = resp_sum.json()
            self.assertEqual(s["capital_source"], "SIMULATED")
            self.assertTrue(s["is_simulated_capital"])


if __name__ == "__main__":
    unittest.main()
