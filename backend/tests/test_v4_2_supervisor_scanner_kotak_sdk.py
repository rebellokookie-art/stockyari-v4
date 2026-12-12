"""V4.2 Verification & Performance Benchmark Suite:
- Official Kotak-Neo v2 SDK signatures (historical_data neosymbol, option_chain, expiries, scrip_master, websocket)
- Zero broker order-placement calls verified statically
- Independent Stock Scanner Agent (breakouts, volume spikes, stale/sample rejection)
- Options Agent leg-level MTM pricing & 6-check safety verification suite
- Central Supervisor per-agent tracking, trade provenance, target/SL progress, error/recovery
- Telegram opportunity, connection-failure, and daily performance report alerts
- Multi-agent throughput & latency performance benchmark
"""
from __future__ import annotations

import ast
import os
import inspect
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.alerts.telegram import TelegramNotifier
from app.autonomy.supervisor import CentralSupervisor
from app.data.kotak_neo_provider import KotakNeoMarketDataProvider
from app.main import app
from app.models.schemas import DataStatus, MarketDataRecord, OptionLeg, Side
from app.strategies.options_engine import evaluate_option_legs_mtm, run_options_safety_suite
from app.strategies.stock_scanner import StockScannerAgent

IST = ZoneInfo("Asia/Kolkata")
API_HEADERS = {"X-Stockyari-API-Key": os.getenv("STOCKYARI_API_KEY", "stockyari-v3-dev-key")}


class FakeKotakV2Client:
    """Strictly implements official Kotak-Neo/kotak-neo-python v2 method signatures."""

    def __init__(self):
        self.calls = []

    def totp_login(self, mobile_number: str, ucc: str, totp: str):
        return {"status": "ok"}

    def totp_validate(self, mpin: str):
        return {"status": "ok"}

    def quotes(self, instrument_tokens, quote_type="all"):
        return {"data": [{"ltp": 1485.0, "best_bid_price": 1484.5, "best_ask_price": 1485.5, "volume": 120000}]}

    def historical_data(self, neosymbol: str, interval: str, from_date: str, to_date: str):
        self.calls.append(("historical_data", neosymbol, interval))
        return {"data": [{"open": 1450.0, "high": 1490.0, "low": 1445.0, "close": 1485.0, "volume": 50000}]}

    def expiries(self, exchange: str, underlying: str, instrument_type: str = "option"):
        self.calls.append(("expiries", exchange, underlying, instrument_type))
        return {"data": ["2026-12-24", "2026-12-31"]}

    def option_chain(self, exchange: str, underlying: str, expiry: str, instrument_type: str = "option", count: int = 40):
        self.calls.append(("option_chain", exchange, underlying, expiry, instrument_type, count))
        return {"data": [{"strike": 24500, "ce_ltp": 140.0, "pe_ltp": 115.0}]}

    def scrip_master(self, exchange_segment: str = "nse_cm"):
        self.calls.append(("scrip_master", exchange_segment))
        return "https://example.com/nse_cm.csv"

    def create_websocket(self, on_message=None, on_error=None, on_open=None, on_close=None):
        self.calls.append(("create_websocket",))
        return {"ws": "mock_sfeed"}


def _build_breakout_candles(base: float = 1400.0, count: int = 30):
    candles = []
    for i in range(count - 1):
        c = base + (i % 4) * 1.5
        candles.append({
            "open": c - 1.0,
            "high": c + 3.0,
            "low": c - 2.0,
            "close": c,
            "volume": 10000,
        })
    # Final bar breaks cleanly above 20-bar high with 2.6x volume surge
    breakout_close = base + 18.0
    candles.append({
        "open": base + 5.0,
        "high": breakout_close + 2.0,
        "low": base + 4.0,
        "close": breakout_close,
        "volume": 26000,
    })
    return candles


class TestV42SupervisorScannerKotakSDK(unittest.TestCase):
    def test_01_official_kotak_v2_signatures_and_no_order_placement(self):
        fake = FakeKotakV2Client()
        provider = KotakNeoMarketDataProvider(consumer_key="ck", client_factory=lambda **kw: fake)
        login_res = provider.login_totp(totp="123456", mobile_number="9999999999", ucc="UCC1", mpin="1234")
        self.assertTrue(login_res["ok"])

        hist = provider.get_historical_candles("RELIANCE", interval="15m", days=5)
        self.assertIsNotNone(hist)
        self.assertIn(("historical_data", "nse_cm|2885", "15min"), fake.calls)

        chain = provider.get_option_chain("NIFTY")
        self.assertIsNotNone(chain)
        self.assertIn(("expiries", "nse_fo", "NIFTY", "option"), fake.calls)
        self.assertIn(("option_chain", "nse_fo", "NIFTY", "2026-12-24", "option", 40), fake.calls)

        sm = provider.get_scrip_master("nse_cm")
        self.assertTrue(str(sm).endswith("nse_cm.csv"))
        ws = provider.create_websocket_feed()
        self.assertIsNotNone(ws)

        # Static AST verification: NEVER call place_order / modify_order / cancel_order
        src = inspect.getsource(KotakNeoMarketDataProvider)
        tree = ast.parse(src)
        forbidden = {"place_order", "modify_order", "cancel_order", "placeOrder"}
        called_attrs = {
            node.func.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        }
        self.assertEqual(called_attrs.intersection(forbidden), set())

    def test_02_stock_scanner_agent_detects_breakouts_and_blocks_sample(self):
        now = datetime(2026, 12, 11, 10, 30, tzinfo=IST)
        scanner = StockScannerAgent()
        candles = _build_breakout_candles(base=1400.0, count=30)
        ltp = candles[-1]["close"]

        live_q = MarketDataRecord("RELIANCE", ltp, "KOTAK_NEO_API", now, now, DataStatus.LIVE)
        alert = scanner.scan_symbol("RELIANCE", live_q, candles, "LIVE", now_ist=now)
        self.assertIsNotNone(alert)
        self.assertEqual(alert["agent_name"], "Stock Scanner Agent")
        self.assertEqual(alert["direction"], "BUY")
        self.assertEqual(alert["breakout_type"], "20_BAR_HIGH_BREAKOUT")
        self.assertGreaterEqual(alert["rvol"], 2.0)
        self.assertGreater(alert["target_1"], alert["entry_price"])
        self.assertLess(alert["stop_loss"], alert["entry_price"])

        # Must refuse SAMPLE and CACHED data
        sample_q = MarketDataRecord("RELIANCE", ltp, "DEMO", now, now, DataStatus.SAMPLE)
        self.assertIsNone(scanner.scan_symbol("RELIANCE", sample_q, candles, "DEMO_SAMPLE", now_ist=now))
        self.assertIsNone(scanner.scan_symbol("RELIANCE", live_q, candles, "CACHED", now_ist=now))

    def test_03_options_mtm_and_six_check_safety_suite(self):
        now = datetime(2026, 12, 11, 10, 30, tzinfo=IST)
        report = run_options_safety_suite(now)
        self.assertTrue(report["all_passed"])
        self.assertEqual(report["passed_count"], 6)
        self.assertEqual(report["total_checks"], 6)

        legs = [
            OptionLeg("NIFTY24500CE", 24500.0, "CE", Side.BUY, 140.0, 1, 25),
            OptionLeg("NIFTY24600CE", 24600.0, "CE", Side.SELL, 90.0, 1, 25),
        ]
        mtm = evaluate_option_legs_mtm(
            legs,
            [
                {"strike": 24500.0, "ce_ltp": 160.0, "pe_ltp": 80.0},
                {"strike": 24600.0, "ce_ltp": 95.0, "pe_ltp": 120.0},
            ],
        )
        # Long +20*25 = +500; Short -5*25 = -125 => Net +375
        self.assertTrue(mtm["valid"])
        self.assertAlmostEqual(mtm["unrealized_pnl"], 375.0, places=2)

    def test_04_central_supervisor_provenance_recovery_and_api_routes(self):
        now = datetime(2026, 12, 11, 10, 45, tzinfo=IST)
        sup = CentralSupervisor()
        sup.record_agent_error("intraday", "Temporary timeout", now)
        self.assertEqual(sup.agents["intraday"].status, "ERROR")
        sup.record_cycle_success("intraday", signals_count=2, now_ist=now)
        self.assertEqual(sup.agents["intraday"].status, "HEALTHY")
        self.assertEqual(sup.agents["intraday"].recovery_count, 1)
        sup.record_missed_cycle("swing", "Feed delayed", now)
        self.assertEqual(sup.agents["swing"].missed_cycles, 1)

        trades = [{
            "order_id": "PAPER-SUP-1",
            "symbol": "RELIANCE",
            "asset_type": "EQUITY_INTRADAY",
            "side": "BUY",
            "strategy_name": "INTRADAY_ORB",
            "quantity": 10,
            "entry_price": 1400.0,
            "stop_loss": 1390.0,
            "target_price": 1420.0,
            "allocated_risk": 100.0,
            "status": "OPEN",
            "reasoning": "Breakout above ORB high",
            "opened_at": now.isoformat(),
        }]
        quotes = {"RELIANCE": MarketDataRecord("RELIANCE", 1410.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE)}
        overview = sup.build_overview(trades, quotes, {"current_equity": 100000.0, "realized_net_pnl": 0.0})
        self.assertEqual(overview["capital_label"], "SIMULATED_PAPER_PORTFOLIO")
        self.assertEqual(len(overview["agents"]), 4)
        self.assertEqual(len(overview["open_trades"]), 1)
        self.assertAlmostEqual(overview["open_trades"][0]["unrealized_pnl"], 100.0, places=2)
        self.assertAlmostEqual(overview["open_trades"][0]["target_progress_pct"], 50.0, places=1)

        # Verify FastAPI endpoints
        client = TestClient(app)
        r_sup = client.get("/api/supervisor/overview", headers=API_HEADERS)
        self.assertEqual(r_sup.status_code, 200)
        self.assertEqual(r_sup.json()["execution_mode"], "PAPER_ONLY")

        r_opt = client.post("/api/options/safety-check", headers=API_HEADERS)
        self.assertEqual(r_opt.status_code, 200)
        self.assertTrue(r_opt.json()["all_passed"])

    def test_05_telegram_opportunity_failure_and_daily_report(self):
        mock_http = MagicMock()
        mock_http.post.return_value = MagicMock(status_code=200)
        notifier = TelegramNotifier(bot_token="tok-123", chat_id="999", enabled=True, http_client=mock_http)

        ok1 = notifier.send_opportunity_alert({
            "alert_id": "SCAN-REL-1",
            "agent_name": "Stock Scanner Agent",
            "symbol": "RELIANCE",
            "direction": "BUY",
            "breakout_type": "20_BAR_HIGH_BREAKOUT",
            "entry_price": 1418.0,
            "stop_loss": 1405.0,
            "target_1": 1444.0,
            "target_2": 1457.0,
            "quality_score": 88.0,
            "rvol": 2.4,
            "reasoning": "Strong breakout",
            "timestamp": "2026-12-11T10:30:00+05:30",
        })
        self.assertTrue(ok1)
        # Duplicate alert blocked
        self.assertFalse(notifier.send_opportunity_alert({"alert_id": "SCAN-REL-1", "symbol": "RELIANCE"}))

        ok2 = notifier.send_connection_failure("KOTAK_NEO_API", "Session expired", "2026-12-11")
        self.assertTrue(ok2)

        ok3 = notifier.send_daily_performance_report(
            {"current_equity": 101250.0, "realized_net_pnl": 1250.0, "unrealized_pnl": 0.0},
            [{"agent_name": "Intraday Agent", "status": "HEALTHY", "cycles_run": 12, "open_trades": 0, "closed_trades": 2, "realized_pnl": 1250.0}],
            "2026-12-11",
        )
        self.assertTrue(ok3)
        self.assertEqual(mock_http.post.call_count, 3)

    def test_06_multi_agent_performance_benchmark(self):
        """Benchmark 100 full Stock Scanner + Options Safety + Supervisor cycles."""
        now = datetime(2026, 12, 11, 11, 0, tzinfo=IST)
        scanner = StockScannerAgent()
        sup = CentralSupervisor()
        candles = _build_breakout_candles(base=1400.0, count=30)
        ltp = candles[-1]["close"]
        quotes = {
            sym: MarketDataRecord(sym, ltp, "KOTAK_NEO_API", now, now, DataStatus.LIVE)
            for sym in ("RELIANCE", "TCS", "HDFCBANK", "INFY", "ICICIBANK", "SBIN")
        }
        candles_map = {sym: {"data_status": "LIVE", "candles": candles} for sym in quotes}

        t0 = time.perf_counter()
        for _ in range(100):
            alerts = scanner.scan_universe(quotes, candles_map, now_ist=now)
            sup.record_cycle_success("stock_scanner", signals_count=len(alerts), now_ist=now)
            sup.build_overview([], quotes, {"current_equity": 100000.0, "realized_net_pnl": 0.0})
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        per_cycle_ms = elapsed_ms / 100.0
        # Must stay well under 50ms per full 6-stock scan + supervisor cycle
        self.assertLess(per_cycle_ms, 50.0, f"Too slow: {per_cycle_ms:.2f}ms/cycle")


if __name__ == "__main__":
    unittest.main(verbosity=2)
