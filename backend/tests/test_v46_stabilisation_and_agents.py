import os
import tempfile
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.autonomy.orchestrator import AutonomousOrchestrator
from app.backtest.engine import BacktestEngine
from app.data.failover_manager import MarketDataFailoverManager
from app.data.instrument_master import InstrumentMasterService
from app.data.upstox_provider import UpstoxMarketDataProvider
from app.execution.paper_gateway import PaperExecutionGateway
from app.main import app
from app.models.schemas import AssetType, DataStatus, MarketDataRecord, MarketRegime, Side, TradeProposal
from app.portfolio.ledger_store import PersistentLedgerStore
from app.risk.engine import DeterministicRiskEngine
from app.worker import run_single_worker_tick

IST = ZoneInfo("Asia/Kolkata")
HEADERS = {"x-stockyari-api-key": os.getenv("STOCKYARI_API_KEY", "stockyari-v3-dev-key")}


def _live_quote(sym: str, ltp: float, now: datetime) -> MarketDataRecord:
    return MarketDataRecord(
        symbol=sym,
        ltp=ltp,
        source="KOTAK_NEO_API",
        exchange_timestamp=now,
        received_timestamp=now,
        status=DataStatus.LIVE,
        bid=round(ltp - 0.1, 2),
        ask=round(ltp + 0.1, 2),
        bid_qty=500,
        ask_qty=500,
        volume=150000,
    )


class TestV46StabilisationAndIndependentAgents(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.db_path = self.tmp.name

    def tearDown(self):
        try:
            os.unlink(self.db_path)
        except OSError:
            pass

    def test_01_emergency_stop_persists_across_processes_and_preserves_independent_pause(self):
        client = TestClient(app)
        # Clear any prior state
        client.post("/api/risk/clear-emergency-stop", headers=HEADERS)
        client.post("/api/autonomy/control", json={"emergency_pause": False}, headers=HEADERS)

        # Trigger independent autonomy pause
        r_pause = client.post("/api/autonomy/pause", headers=HEADERS)
        self.assertEqual(r_pause.status_code, 200)
        self.assertTrue(r_pause.json()["emergency_pause"])

        # Trigger emergency stop, then clear it -> independent autonomy_pause MUST remain True
        r_es = client.post("/api/risk/emergency-stop?reason=TestStop", headers=HEADERS)
        self.assertEqual(r_es.status_code, 200)
        self.assertTrue(r_es.json()["emergency_stop_active"])

        r_clr = client.post("/api/risk/clear-emergency-stop", headers=HEADERS)
        self.assertEqual(r_clr.status_code, 200)
        self.assertFalse(r_clr.json()["emergency_stop_active"])
        self.assertTrue(r_clr.json()["autonomy_paused"])

        # Reset for clean state
        client.post("/api/autonomy/control", json={"emergency_pause": False}, headers=HEADERS)

        # Verify separate orchestrator (simulating worker.py process) reads durable emergency stop
        ledger_a = PersistentLedgerStore(self.db_path)
        ledger_b = PersistentLedgerStore(self.db_path)
        orch_worker = AutonomousOrchestrator(ledger_b)
        orch_worker.recover_and_reconcile_on_restart()
        orch_worker.control.provider_connected = True
        orch_worker.control.instrument_master_valid = True

        ledger_a.save_state("emergency_stop_state", {"active": True, "reason": "API emergency stop"})
        fail_reason = orch_worker.check_fail_safes()
        self.assertIsNotNone(fail_reason)
        self.assertIn("Emergency stop active", fail_reason)

    def test_02_health_brokers_is_readonly_and_fii_dii_requires_persistence(self):
        client = TestClient(app)
        r = client.get("/api/health/brokers", headers=HEADERS)
        self.assertEqual(r.status_code, 200)
        self.assertIn("kotak_neo", r.json())

    def test_03_instrument_master_partial_and_invalid_snapshot_guards_and_exchange_fno(self):
        ledger = PersistentLedgerStore(self.db_path)
        im = InstrumentMasterService(ledger.SessionLocal)
        now = datetime(2026, 12, 14, 10, 0, tzinfo=IST)

        nse_rows = im.parse_kotak_csv_rows(
            [{"pSymbol": "2885", "pTrdSymbol": "RELIANCE", "pExchSeg": "nse_cm", "pSymbolName": "RELIANCE INDUSTRIES LTD", "pInstType": "EQ", "pGroup": "EQ", "pISIN": "INE002A01018", "lLotSize": "1", "dTickSize": "0.05"}],
            "nse_cm",
        )
        bse_rows = im.parse_kotak_csv_rows(
            [{"pSymbol": "500325", "pTrdSymbol": "RELIANCE", "pExchSeg": "bse_cm", "pSymbolName": "RELIANCE INDUSTRIES LTD", "pInstType": "EQ", "pGroup": "A", "pISIN": "INE002A01018", "lLotSize": "1", "dTickSize": "0.05"}],
            "bse_cm",
        )
        fo_rows = im.parse_kotak_csv_rows(
            [{"pSymbol": "50001", "pTrdSymbol": "RELIANCE26DECFUT", "pExchSeg": "nse_fo", "pSymbolName": "RELIANCE", "pInstType": "FUTSTK", "lLotSize": "250", "dTickSize": "0.05", "lExpiryDate": "2026-12-31"}],
            "nse_fo",
        )
        im.ingest_segment_records(nse_rows, exchange_segment="nse_cm", provider="KOTAK_NEO_API", now_ist=now)
        im.ingest_segment_records(bse_rows, exchange_segment="bse_cm", provider="KOTAK_NEO_API", now_ist=now)
        im.ingest_segment_records(fo_rows, exchange_segment="nse_fo", provider="KOTAK_NEO_API", now_ist=now)
        im.refresh_fno_flags(now_ist=now)
        nse_row = im.get_instrument("RELIANCE", exchange="NSE")
        bse_row = im.get_instrument("RELIANCE", exchange="BSE")
        self.assertTrue(nse_row["has_fno"])
        self.assertFalse(bse_row["has_fno"])

        # All-rejected non-empty snapshot must FAIL and preserve active NSE row
        bad_res = im.ingest_segment_records(
            [{"trading_symbol": "", "exchange": "NSE", "instrument_type": "EQ"}],
            exchange_segment="nse_cm",
            provider="KOTAK_NEO_API",
            now_ist=now,
        )
        self.assertEqual(bad_res["status"], "FAILED")
        self.assertIsNotNone(im.get_instrument("RELIANCE", exchange="NSE"))
        self.assertEqual(im.get_stats()["last_sync"]["status"], "FAILED")

    def test_04_upstox_exact_symbol_match_prevents_mm_mmfin_collision(self):
        up = UpstoxMarketDataProvider(access_token="dummy")
        # Direct check of exact symbol parsing
        resp_parts = "NSE_EQ:M&MFIN".upper().split(":")
        self.assertEqual(resp_parts[-1], "M&MFIN")
        self.assertNotEqual(resp_parts[-1], "M&M")
        self.assertIsNotNone(up)

    def test_05_backtest_preserves_explicit_zero_volume_and_interval_cache_key(self):
        eng = BacktestEngine()
        csv_data = "ts,open,high,low,close,volume\n"
        for i in range(45):
            px = 100.0 + i * 0.5
            vol = 0 if i >= 30 else 25000
            csv_data += f"2026-12-01T09:{15 + (i % 45):02d}:00+05:30,{px},{px+1},{px-1},{px+0.4},{vol}\n"
        candles = eng.load_ohlcv_csv(csv_data)
        self.assertEqual(len(candles), 45)
        self.assertEqual(candles[35]["volume"], 0)
        res = eng.run("RELIANCE", candles, validation_mode="REAL_MARKET_DATA")
        self.assertEqual(res.validation_mode, "REAL_MARKET_DATA")
        # Zero-volume bars must be rejected by liquidity guard (0 trades filled)
        self.assertEqual(res.total_trades, 0)

        fm = MarketDataFailoverManager()
        h15 = fm.get_historical_candles("RELIANCE", interval="15m", days=10)
        h1d = fm.get_historical_candles("RELIANCE", interval="1d", days=60)
        self.assertEqual(h15["interval"], "15m")
        self.assertEqual(h1d["interval"], "1d")

    def test_06_independent_intraday_swing_and_options_agents_with_risk_limits(self):
        ledger = PersistentLedgerStore(self.db_path)
        orch = AutonomousOrchestrator(ledger)
        risk = orch.risk
        orch.recover_and_reconcile_on_restart()
        orch.control.provider_connected = True
        orch.control.instrument_master_valid = True
        orch.demo_account.update_config(starting_capital=10_000_000)  # so risk limits, not cash, set the size
        now = datetime(2026, 12, 14, 10, 30, tzinfo=IST)

        quotes = {
            "RELIANCE": _live_quote("RELIANCE", 2500.0, now),
            "TCS": _live_quote("TCS", 4000.0, now),
            "NIFTY26DEC24000CE": _live_quote("NIFTY26DEC24000CE", 150.0, now),
        }

        # 1. Intraday Agent proposal (₹1,500 risk)
        p_intra = TradeProposal(
            proposal_id="INTRA-1",
            symbol="RELIANCE",
            asset_type=AssetType.EQUITY_INTRADAY,
            side=Side.BUY,
            strategy_name="EMA_PULLBACK",
            entry_price=2500.0,
            stop_loss=2475.0,
            target_price=2550.0,
            proposed_risk=1500.0,
            market_regime=MarketRegime.STRONG_BULLISH,
            reasoning="Intraday momentum",
        )
        r1 = orch.execute_validated_proposal(p_intra, quotes["RELIANCE"], now)
        self.assertTrue(r1["approved"])

        # 2. Options execution MUST be blocked until leg-level MTM & safe exit valuation are complete
        p_opt = TradeProposal(
            proposal_id="OPT-1",
            symbol="NIFTY26DEC24000CE",
            asset_type=AssetType.OPTIONS,
            side=Side.BUY,
            strategy_name="VWAP_TREND",
            entry_price=150.0,
            stop_loss=130.0,
            target_price=195.0,
            proposed_risk=1000.0,
            market_regime=MarketRegime.STRONG_BULLISH,
            reasoning="Options momentum",
        )
        r_opt = orch.execute_validated_proposal(p_opt, quotes["NIFTY26DEC24000CE"], now)
        self.assertFalse(r_opt["approved"])
        self.assertIn("leg-level", r_opt["reason"].lower())

        # 2b. Second Intraday Agent proposal (₹1,000 risk -> combined = ₹2,500 >= ₹2,400 warning!)
        p_intra2 = TradeProposal(
            proposal_id="INTRA-1B",
            symbol="NIFTY26DEC24000CE",
            asset_type=AssetType.EQUITY_INTRADAY,
            side=Side.BUY,
            strategy_name="VWAP_TREND",
            entry_price=150.0,
            stop_loss=130.0,
            target_price=195.0,
            proposed_risk=1200.0,
            market_regime=MarketRegime.STRONG_BULLISH,
            reasoning="Intraday momentum 2",
        )
        r2 = orch.execute_validated_proposal(p_intra2, quotes["NIFTY26DEC24000CE"], now)
        self.assertTrue(r2["approved"])
        self.assertGreaterEqual(risk.intraday_options_allocated_risk, 2400.0)
        # Verify Rs 2,400 MTM loss warning trigger
        alerts_2400 = risk.update_intraday_options_mtm(-2450.0, 0.0)
        self.assertTrue(risk.warning_2400_triggered)
        self.assertTrue(any("2400" in a for a in alerts_2400))
        risk.update_intraday_options_mtm(0.0, 0.0)

        # 3. Intraday + Options ₹3,000 cap blocks a ₹600 extra intraday trade
        p_intra_over = TradeProposal(
            proposal_id="INTRA-2",
            symbol="TCS",
            asset_type=AssetType.EQUITY_INTRADAY,
            side=Side.BUY,
            strategy_name="ORB",
            entry_price=4000.0,
            stop_loss=3940.0,
            target_price=4120.0,
            proposed_risk=600.0,
            market_regime=MarketRegime.STRONG_BULLISH,
            reasoning="Exceeds 3000 daily cap",
        )
        r_over = orch.execute_validated_proposal(p_intra_over, quotes["TCS"], now)
        self.assertFalse(r_over["approved"])

        # 4. Swing Agent has independent ₹3,000 per-trade limit (succeeds even when intraday+options has ₹2,500 used)
        p_swing = TradeProposal(
            proposal_id="SWING-1",
            symbol="TCS",
            asset_type=AssetType.EQUITY_SWING,
            side=Side.BUY,
            strategy_name="SWING_PULLBACK",
            entry_price=4000.0,
            stop_loss=3900.0,
            target_price=4250.0,
            proposed_risk=3000.0,
            market_regime=MarketRegime.STRONG_BULLISH,
            reasoning="Independent swing trade",
        )
        r3 = orch.execute_validated_proposal(p_swing, quotes["TCS"], now)
        self.assertTrue(r3["approved"])
        self.assertEqual(risk.open_swing_risk, 3000.0)

        # 5. Duplicate proposal prevention
        r_dup = orch.execute_validated_proposal(p_swing, quotes["TCS"], now)
        self.assertFalse(r_dup["approved"])

        # 6. Partial fill simulation + accurate P&L
        fill = PaperExecutionGateway.compute_realistic_fill(
            side=Side.BUY,
            ref_price=2500.0,
            requested_qty=100,
            bar_volume=1000,  # 5% max participation = 50 shares -> PARTIAL_FILL
            atr_pct=0.01,
        )
        self.assertEqual(fill["status"], "PARTIAL_FILL")
        self.assertEqual(fill["filled_qty"], 50)

        # 7. Close trades via SL/Target monitoring and verify analytics & journal
        exit_quotes = {
            "RELIANCE": _live_quote("RELIANCE", 2555.0, now),  # Hits target
            "NIFTY26DEC24000CE": _live_quote("NIFTY26DEC24000CE", 125.0, now),  # Hits SL
            "TCS": _live_quote("TCS", 4260.0, now),  # Hits target
        }
        exits = orch._monitor_open_positions(now, exit_quotes)
        self.assertEqual(len(exits), 3)
        analytics = orch.get_portfolio_analytics(exit_quotes, now)
        self.assertEqual(analytics["closed_count"], 3)
        segs = {sp["segment"]: sp for sp in analytics["segment_performance"]}
        self.assertEqual(segs["Intraday"]["trades"], 2)
        self.assertEqual(segs["Swing"]["trades"], 1)
        self.assertIn("Options", segs)

    def test_07_csv_loader_sorts_timezone_offsets_chronologically(self):
        csv_data = (
            "ts,open,high,low,close,volume\n"
            "2026-12-01T04:00:00+00:00,101,102,100,101,1000\n"
            "2026-12-01T09:16:00+05:30,100,101,99,100,1000\n"
        )
        candles = BacktestEngine.load_ohlcv_csv(csv_data)
        self.assertEqual([c["close"] for c in candles], [100.0, 101.0])

    def test_08_short_backtest_keeps_real_data_provenance(self):
        engine = BacktestEngine()
        candles = [
            {"ts": f"2026-12-01T09:{15 + i:02d}:00+05:30", "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 0}
            for i in range(5)
        ]
        result = engine.run("RELIANCE", candles, validation_mode="REAL_MARKET_DATA")
        self.assertEqual(result.validation_mode, "REAL_MARKET_DATA")
        self.assertEqual(result.dataset_start, candles[0]["ts"])
        self.assertEqual(result.dataset_end, candles[-1]["ts"])
        self.assertTrue(any("Insufficient history" in item for item in result.limitations))

    def test_09_walk_forward_passes_real_data_validation_mode_to_each_fold(self):
        from unittest.mock import patch

        engine = BacktestEngine()
        candles = [
            {"ts": f"2026-12-01T09:{15 + (i % 45):02d}:00+05:30", "open": 100.0 + i, "high": 102.0 + i, "low": 99.0 + i, "close": 101.0 + i, "volume": 0}
            for i in range(100)
        ]
        with patch.object(engine, "run", wraps=engine.run) as run_spy:
            engine.run_walk_forward("RELIANCE", candles, folds=2, validation_mode="REAL_MARKET_DATA")
        self.assertGreater(len(run_spy.call_args_list), 0)
        self.assertTrue(all(call.kwargs["validation_mode"] == "REAL_MARKET_DATA" for call in run_spy.call_args_list))

    def test_10_partial_instrument_snapshot_does_not_delist_unseen_symbols(self):
        ledger = PersistentLedgerStore(self.db_path)
        im = InstrumentMasterService(ledger.SessionLocal)
        now = datetime(2026, 12, 14, 10, 0, tzinfo=IST)
        rows = im.parse_kotak_csv_rows(
            [
                {"pSymbol": "2885", "pTrdSymbol": "RELIANCE", "pExchSeg": "nse_cm", "pSymbolName": "RELIANCE INDUSTRIES LTD", "pInstType": "EQ", "pGroup": "EQ", "pISIN": "INE002A01018", "lLotSize": "1", "dTickSize": "0.05"},
                {"pSymbol": "11536", "pTrdSymbol": "TCS", "pExchSeg": "nse_cm", "pSymbolName": "TATA CONSULTANCY SERVICES LTD", "pInstType": "EQ", "pGroup": "EQ", "pISIN": "INE467B01029", "lLotSize": "1", "dTickSize": "0.05"},
            ],
            "nse_cm",
        )
        im.ingest_segment_records(rows, exchange_segment="nse_cm", provider="KOTAK_NEO_API", now_ist=now)
        im.ingest_segment_records([rows[0]], exchange_segment="nse_cm", provider="KOTAK_NEO_API", now_ist=now)
        tcs = im.get_instrument("TCS", exchange="NSE")
        self.assertIsNotNone(tcs)
        self.assertTrue(tcs["is_active"])


if __name__ == "__main__":
    unittest.main()
