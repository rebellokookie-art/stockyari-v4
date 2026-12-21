"""Comprehensive automated tests for dynamic NSE/BSE instrument master,
Kotak Neo + Upstox failover, rate limiting, data integrity, and full-market scanner.
"""

from __future__ import annotations

import gzip
import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.config import RISK_POLICY
from app.data.failover_manager import MarketDataFailoverManager
from app.data.instrument_master import InstrumentMasterService
from app.data.kotak_neo_provider import KotakNeoMarketDataProvider
from app.data.rate_limiter import TokenBucketRateLimiter
from app.data.upstox_provider import UpstoxMarketDataProvider
from app.models.schemas import DataStatus, MarketDataRecord
from app.portfolio.ledger_store import PersistentLedgerStore
from app.strategies.stock_scanner import ScannerFilter, StockScannerAgent

IST = ZoneInfo("Asia/Kolkata")
# Always-future F&O expiry; a fixed date would silently expire and break has_fno/expiry assertions.
FNO_EXPIRY = (datetime.now(IST).date() + timedelta(days=20)).isoformat()


def _make_candles(base: float, count: int = 30, step: float = 1.5, vol_base: int = 10000, last_vol_mult: float = 1.0, last_range_mult: float = 1.0):
    now = datetime(2026, 12, 11, 10, 30, tzinfo=IST)
    candles = []
    px = base
    for i in range(count):
        ts = (now - timedelta(minutes=(count - i) * 15)).isoformat()
        delta = (-step * 0.85) if (i % 2 == 1 and i < count - 5) else step
        o = round(px, 2)
        c = round(px + delta, 2)
        rng = max(1.0, abs(step) * 1.4) * (last_range_mult if i == count - 1 else 1.0)
        h = round(max(o, c) + rng, 2)
        l = round(min(o, c) - rng * 0.4, 2)
        vol = int(vol_base * (last_vol_mult if i == count - 1 else 1.0))
        candles.append({"ts": ts, "open": o, "high": h, "low": l, "close": c, "volume": vol})
        px = c
    return candles


class TestDynamicInstrumentMasterAndScanner(unittest.TestCase):
    def setUp(self):
        self.ledger = PersistentLedgerStore(":memory:")

    def test_01_kotak_csv_parsing_dedup_and_validation(self):
        csv_text = (
            "pSymbol,pTrdSymbol,pExchSeg,pSymbolName,pInstType,pGroup,pISIN,lLotSize,dTickSize\n"
            "2885,RELIANCE,nse_cm,RELIANCE INDUSTRIES LTD,EQ,EQ,INE002A01018,1,0.05\n"
            "2885,RELIANCE,nse_cm,RELIANCE INDUSTRIES LTD,EQ,EQ,INE002A01018,1,0.05\n"  # duplicate
            "10576,NIFTYBEES,nse_cm,NIPPON INDIA ETF NIFTY BEES,EQ,EQ,INF204KB14I2,1,0.01\n"
            ",BADSYM,nse_cm,INVALID ROW,EQ,EQ,,0,0.05\n"  # invalid lot_size=0
            "Nifty 50,Nifty 50,nse_cm,Nifty 50,INDEX,INDEX,,1,0.05\n"
        )

        class FakeKotak:
            def is_healthy(self):
                return True

            def get_scrip_master(self, exchange_segment="nse_cm"):
                return csv_text if exchange_segment == "nse_cm" else None

        svc = InstrumentMasterService(self.ledger.SessionLocal, kotak_provider=FakeKotak())
        res = svc.sync_all(segments=["nse_cm"], prefer_provider="KOTAK")
        seg_res = res["segments"][0]
        self.assertEqual(seg_res["status"], "SUCCESS")
        self.assertEqual(seg_res["provider"], "KOTAK_NEO_API")
        self.assertEqual(seg_res["deduplicated"], 1)
        self.assertEqual(seg_res["invalid_skipped"], 1)
        stats = svc.get_stats()
        self.assertEqual(stats["by_exchange_type"]["NSE"]["EQUITY"], 1)
        self.assertEqual(stats["by_exchange_type"]["NSE"]["ETF"], 1)
        self.assertEqual(stats["by_exchange_type"]["NSE"]["INDEX"], 1)

    def test_02_upstox_backup_sync_nse_bse_isin_mapping_and_fno_discovery(self):
        nse_payload = [
            {"segment": "NSE_EQ", "exchange": "NSE", "trading_symbol": "RELIANCE", "name": "RELIANCE INDUSTRIES LTD", "instrument_type": "EQ", "isin": "INE002A01018", "instrument_key": "NSE_EQ|INE002A01018", "lot_size": 1, "tick_size": 0.05},
            {"segment": "NSE_EQ", "exchange": "NSE", "trading_symbol": "CASHONLY", "name": "CASH ONLY CORP LTD", "instrument_type": "EQ", "isin": "INE999Z01011", "instrument_key": "NSE_EQ|INE999Z01011", "lot_size": 1, "tick_size": 0.05},
            {"segment": "NSE_INDEX", "exchange": "NSE", "trading_symbol": "Nifty 50", "name": "Nifty 50", "instrument_type": "INDEX", "instrument_key": "NSE_INDEX|Nifty 50", "lot_size": 1, "tick_size": 0.05},
            {"segment": "NSE_FO", "exchange": "NSE", "trading_symbol": "RELIANCE26DECFUT", "underlying_symbol": "RELIANCE", "name": "RELIANCE", "instrument_type": "FUT", "instrument_key": "NSE_FO|50001", "expiry": FNO_EXPIRY, "lot_size": 250, "tick_size": 0.05},
            {"segment": "NSE_FO", "exchange": "NSE", "trading_symbol": "RELIANCE26DEC1400CE", "underlying_symbol": "RELIANCE", "name": "RELIANCE", "instrument_type": "CE", "instrument_key": "NSE_FO|50002", "expiry": FNO_EXPIRY, "strike_price": 1400.0, "lot_size": 250, "tick_size": 0.05},
        ]
        bse_payload = [
            {"segment": "BSE_EQ", "exchange": "BSE", "trading_symbol": "RELIANCE", "name": "RELIANCE INDUSTRIES LTD", "instrument_type": "A", "isin": "INE002A01018", "instrument_key": "BSE_EQ|INE002A01018", "lot_size": 1, "tick_size": 0.05},
            {"segment": "BSE_INDEX", "exchange": "BSE", "trading_symbol": "SENSEX", "name": "BSE SENSEX", "instrument_type": "INDEX", "instrument_key": "BSE_INDEX|SENSEX", "lot_size": 1, "tick_size": 0.05},
            {"segment": "BSE_FO", "exchange": "BSE", "trading_symbol": "SENSEX26DEC80000PE", "underlying_symbol": "SENSEX", "name": "SENSEX", "instrument_type": "PE", "instrument_key": "BSE_FO|60001", "expiry": FNO_EXPIRY, "strike_price": 80000.0, "lot_size": 10, "tick_size": 0.05},
        ]

        mock_http = MagicMock()

        def fake_get(url, **kw):
            resp = MagicMock()
            resp.raise_for_status.return_value = None
            data = nse_payload if "NSE.json.gz" in url else bse_payload
            resp.content = gzip.compress(json.dumps(data).encode("utf-8"))
            return resp

        mock_http.get.side_effect = fake_get
        svc = InstrumentMasterService(self.ledger.SessionLocal, kotak_provider=None, http_client=mock_http)
        res = svc.sync_all()

        # NSE + BSE cross-exchange ISIN mapping
        cross = svc.get_cross_exchange_mapping("INE002A01018")
        self.assertEqual({r["exchange"] for r in cross}, {"NSE", "BSE"})

        # Never assume every listed security has F&O
        rel = svc.get_instrument("RELIANCE", exchange="NSE")
        cash_only = svc.get_instrument("CASHONLY", exchange="NSE")
        self.assertTrue(rel["has_fno"])
        self.assertFalse(cash_only["has_fno"])

        # Dynamic F&O contracts, expiries, strikes, lot sizes
        self.assertEqual(svc.get_expiries("RELIANCE"), [FNO_EXPIRY])
        self.assertEqual(svc.get_strikes("RELIANCE", FNO_EXPIRY), [1400.0])
        self.assertEqual(svc.get_lot_size("RELIANCE"), 250)
        self.assertEqual(svc.get_lot_size("SENSEX", exchange="BSE"), 10)
        self.assertEqual(len(svc.get_fno_contracts("CASHONLY")), 0)

        # Universal search by company name & trading symbol
        by_name = svc.search(query="Reliance Industries")
        self.assertGreaterEqual(by_name["total"], 2)
        by_sym = svc.search(query="CASHONLY")
        self.assertEqual(by_sym["items"][0]["trading_symbol"], "CASHONLY")

    def test_03_newly_listed_and_delisted_incremental_updates(self):
        svc = InstrumentMasterService(self.ledger.SessionLocal)
        t1 = datetime(2026, 12, 12, 9, 0, tzinfo=IST)
        t2 = datetime(2026, 12, 13, 9, 0, tzinfo=IST)

        batch_1 = [
            {"exchange": "NSE", "exchange_segment": "nse_cm", "instrument_type": "EQUITY", "trading_symbol": "ALPHA", "company_name": "Alpha Ltd", "lot_size": 1, "tick_size": 0.05},
            {"exchange": "NSE", "exchange_segment": "nse_cm", "instrument_type": "EQUITY", "trading_symbol": "OLDCO", "company_name": "Old Co Ltd", "lot_size": 1, "tick_size": 0.05},
        ]
        r1 = svc.ingest_segment_records(batch_1, "nse_cm", "KOTAK_NEO_API", now_ist=t1)
        self.assertEqual(r1["inserted"], 2)
        self.assertEqual(r1["newly_listed"], 0)  # initial seed

        # Second sync: OLDCO delisted, NEWIPO newly listed
        batch_2 = [
            {"exchange": "NSE", "exchange_segment": "nse_cm", "instrument_type": "EQUITY", "trading_symbol": "ALPHA", "company_name": "Alpha Ltd", "lot_size": 1, "tick_size": 0.05},
            {"exchange": "NSE", "exchange_segment": "nse_cm", "instrument_type": "EQUITY", "trading_symbol": "NEWIPO", "company_name": "New IPO Ltd", "lot_size": 1, "tick_size": 0.05},
        ]
        # This fixture represents a provider-confirmed complete snapshot.
        r2 = svc.ingest_segment_records(
            batch_2, "nse_cm", "KOTAK_NEO_API", mark_missing_delisted=True, now_ist=t2
        )
        self.assertEqual(r2["newly_listed"], 1)
        self.assertEqual(r2["delisted"], 1)

        self.assertIsNone(svc.get_instrument("OLDCO"))  # inactive excluded
        new_ipo = svc.get_instrument("NEWIPO")
        self.assertIsNotNone(new_ipo)
        self.assertTrue(new_ipo["is_newly_listed"])

    def test_04_rate_limit_and_missing_broker_data_never_becomes_sample(self):
        limiter = TokenBucketRateLimiter(rate_per_sec=1.0, burst=2)
        self.assertTrue(limiter.try_acquire())
        self.assertTrue(limiter.try_acquire())
        self.assertFalse(limiter.try_acquire())  # burst exhausted

        # Configured/healthy Upstox fails -> must return UNAVAILABLE (or CACHED), NEVER DEMO_SAMPLE
        mock_http = MagicMock()
        mock_http.get.side_effect = RuntimeError("429 Too Many Requests")
        upstox = UpstoxMarketDataProvider(access_token="live-token", http_client=mock_http)
        svc = InstrumentMasterService(self.ledger.SessionLocal)
        svc.ingest_segment_records(
            [{"exchange": "NSE", "exchange_segment": "nse_cm", "instrument_type": "EQUITY", "trading_symbol": "TCS", "company_name": "TCS", "upstox_instrument_key": "NSE_EQ|INE467B01029", "lot_size": 1, "tick_size": 0.05}],
            "nse_cm",
            "UPSTOX_API",
        )
        failover = MarketDataFailoverManager(upstox=upstox, instrument_master=svc)

        rec = failover.get_quote("TCS", allow_demo_preview=True)
        self.assertEqual(rec.status, DataStatus.UNAVAILABLE)
        self.assertNotEqual(rec.status, DataStatus.SAMPLE)

        # Unmapped symbol must be INVALID when instrument master is populated
        unmapped = failover.get_quote("UNKNOWNXYZ", allow_demo_preview=True)
        self.assertEqual(unmapped.status, DataStatus.INVALID)

    def test_05_full_market_scanner_8_signals_and_filters_beyond_12_stocks(self):
        # Seed 20 NSE/BSE stocks (proving >12 stock universe support)
        svc = InstrumentMasterService(self.ledger.SessionLocal)
        records = []
        for i in range(1, 21):
            sym = f"STK{i:02d}"
            records.append({
                "exchange": "NSE" if i <= 15 else "BSE",
                "exchange_segment": "nse_cm" if i <= 15 else "bse_cm",
                "instrument_type": "EQUITY",
                "trading_symbol": sym,
                "company_name": f"Stock {i} Ltd",
                "sector": "IT" if i <= 10 else "BANKING",
                "market_cap_tier": "LARGE" if i <= 8 else "MID",
                "kotak_token": str(1000 + i),
                "lot_size": 1,
                "tick_size": 0.05,
            })
        svc.ingest_segment_records([r for r in records if r["exchange"] == "NSE"], "nse_cm", "KOTAK_NEO_API")
        svc.ingest_segment_records([r for r in records if r["exchange"] == "BSE"], "bse_cm", "KOTAK_NEO_API")
        # Give STK01 active F&O
        svc.ingest_segment_records(
            [{"exchange": "NSE", "exchange_segment": "nse_fo", "instrument_type": "FUTSTK", "trading_symbol": "STK01FUT", "underlying_symbol": "STK01", "company_name": "Stock 1", "expiry": FNO_EXPIRY, "lot_size": 500, "tick_size": 0.05}],
            "nse_fo",
            "KOTAK_NEO_API",
        )
        svc.refresh_fno_flags(now_ist=datetime(2026, 12, 13, 9, 0, tzinfo=IST))

        universe = svc.get_scan_universe()
        self.assertEqual(len(universe), 20)

        now = datetime(2026, 12, 11, 10, 30, tzinfo=IST)
        inst_map = {r["trading_symbol"]: r for r in universe}
        quotes = {}
        candles_map = {}

        for i in range(1, 21):
            sym = f"STK{i:02d}"
            c_list = _make_candles(100.0 + i * 10, count=30, step=1.8, vol_base=20000, last_vol_mult=2.5, last_range_mult=2.0)
            ltp = c_list[-1]["close"] + 1.5  # breakout above 20-bar high
            quotes[sym] = MarketDataRecord(sym, ltp, "KOTAK_NEO_API", now, now, DataStatus.LIVE, volume=500000 + i * 1000)
            candles_map[sym] = {"data_status": "LIVE", "candles": c_list}

        scanner = StockScannerAgent(min_rvol=1.4, min_score=65.0)
        all_alerts = scanner.scan_universe(
            quotes,
            candles_map,
            now_ist=now,
            instruments_by_symbol=inst_map,
            benchmark_return_pct=0.5,
        )
        self.assertEqual(len(all_alerts), 20)

        stk01_alert = next(a for a in all_alerts if a["symbol"] == "STK01")
        for expected_sig in ("BREAKOUT", "UNUSUAL_VOLUME", "RELATIVE_STRENGTH", "MOMENTUM", "VOLATILITY_EXPANSION", "SECTOR_ROTATION", "FNO_OPPORTUNITY"):
            self.assertIn(expected_sig, stk01_alert["signals"])

        stk02_alert = next(a for a in all_alerts if a["symbol"] == "STK02")
        self.assertNotIn("FNO_OPPORTUNITY", stk02_alert["signals"])

        # Test filters: BSE only, F&O only
        bse_only = scanner.scan_universe(quotes, candles_map, now_ist=now, instruments_by_symbol=inst_map, filters=ScannerFilter(exchange="BSE"))
        self.assertEqual(len(bse_only), 5)
        fno_only = scanner.scan_universe(quotes, candles_map, now_ist=now, instruments_by_symbol=inst_map, filters=ScannerFilter(has_fno_only=True))
        self.assertEqual([a["symbol"] for a in fno_only], ["STK01"])

    def test_06_paper_only_and_risk_policy_intact(self):
        self.assertEqual(RISK_POLICY.EXECUTION_MODE, "PAPER_ONLY")
        self.assertEqual(RISK_POLICY.COMBINED_INTRADAY_OPTIONS_DAILY_RISK, 3000.0)
        self.assertEqual(RISK_POLICY.DAILY_LOSS_WARNING_THRESHOLD, 2400.0)
        self.assertEqual(RISK_POLICY.SWING_MAX_RISK_PER_TRADE, 3000.0)


if __name__ == "__main__":
    unittest.main()
