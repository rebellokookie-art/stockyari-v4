from __future__ import annotations

import math
from datetime import datetime, timedelta
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

from app.data.data_validator import MarketDataValidator
from app.data.failover_manager import MarketDataFailoverManager, UPSTOX_INTERVALS
from app.data.instrument_master import InstrumentMasterService
from app.data.kotak_neo_provider import KotakNeoMarketDataProvider
from app.data.upstox_provider import UpstoxMarketDataProvider
from app.models.schemas import DataStatus, MarketDataRecord

IST = ZoneInfo("Asia/Kolkata")


def test_failover_rejects_hours_old_live_quote_and_demotes_recent_stale_to_cached():
    now = datetime.now(IST)
    two_hours_ago = now - timedelta(hours=2)
    old_rec = MarketDataRecord(
        symbol="RELIANCE",
        ltp=1300.0,
        source="KOTAK_NEO_API",
        exchange_timestamp=two_hours_ago,
        received_timestamp=two_hours_ago,
        status=DataStatus.LIVE,
    )
    kotak = KotakNeoMarketDataProvider(consumer_key="ck")
    kotak.rest_ready = True
    kotak.get_quote = MagicMock(return_value=old_rec)
    kotak.get_quotes_batch = MagicMock(return_value={"RELIANCE": old_rec})
    fm = MarketDataFailoverManager(kotak=kotak)

    # Hours-old LIVE quote must never be returned as LIVE (even with allow_demo_preview=True)
    got = fm.get_quote("RELIANCE", allow_demo_preview=True)
    assert got.status == DataStatus.UNAVAILABLE

    batch = fm.get_quotes_batch(["RELIANCE"], allow_demo_preview=True)
    assert batch["RELIANCE"].status == DataStatus.UNAVAILABLE

    # 60s old quote mislabeled LIVE by upstream is safely downgraded to CACHED
    one_min_ago = now - timedelta(seconds=60)
    stale_60 = MarketDataRecord(
        symbol="RELIANCE",
        ltp=1305.0,
        source="KOTAK_NEO_API",
        exchange_timestamp=one_min_ago,
        received_timestamp=one_min_ago,
        status=DataStatus.LIVE,
    )
    kotak.get_quote = MagicMock(return_value=stale_60)
    got_cached = fm.get_quote("RELIANCE")
    assert got_cached.status == DataStatus.CACHED
    assert got_cached.ltp == 1305.0


def test_validator_rejects_nan_inf_and_stale_receipt_timestamps():
    now = datetime.now(IST)
    validator = MarketDataValidator(max_staleness_seconds=15.0)

    nan_rec = MarketDataRecord("RELIANCE", float("nan"), "KOTAK_NEO_API", now, now, DataStatus.LIVE)
    rep_nan = validator.validate_quote(nan_rec, now)
    assert rep_nan.valid is False

    inf_rec = MarketDataRecord("RELIANCE", float("inf"), "KOTAK_NEO_API", now, now, DataStatus.LIVE, bid=10.0, ask=float("nan"))
    rep_inf = validator.validate_quote(inf_rec, now)
    assert rep_inf.valid is False

    # Exchange timestamp looks fresh relative to itself, but receipt_timestamp is 90s old
    stale_rx = MarketDataRecord("RELIANCE", 1300.0, "KOTAK_NEO_API", now - timedelta(seconds=90), now - timedelta(seconds=90), DataStatus.LIVE)
    rep_rx = validator.validate_quote(stale_rx, now)
    assert rep_rx.valid is False
    assert rep_rx.stale_detected is True


def test_upstox_list_option_chain_defaults_delayed_and_timestamped_live():
    now = datetime.now(IST)
    exp = (now.date() + timedelta(days=7)).isoformat()

    upstox = UpstoxMarketDataProvider(access_token="tok")
    upstox.get_option_chain = MagicMock(return_value=[
        {"strike": 24500.0, "ce_ltp": 150.0, "pe_ltp": 120.0, "ce_oi": 50000, "pe_oi": 60000, "expiry": exp, "spot": 24520.0, "lot_size": 25}
    ])
    fm = MarketDataFailoverManager(upstox=upstox)
    oc = fm.get_option_chain("NIFTY")
    assert oc["data_status"] == "DELAYED"  # No timestamp on Upstox list payload

    # Explicit fresh timestamp qualifies as LIVE
    upstox.get_option_chain = MagicMock(return_value=[
        {"strike": 24500.0, "ce_ltp": 150.0, "pe_ltp": 120.0, "ce_oi": 50000, "pe_oi": 60000, "expiry": exp, "spot": 24520.0, "lot_size": 25, "timestamp": now.isoformat()}
    ])
    oc_live = fm.get_option_chain("NIFTY")
    assert oc_live["data_status"] == "LIVE"


def test_upstox_tick_size_and_kotak_chronological_sort_and_1h_failover():
    rows = InstrumentMasterService.parse_upstox_records([
        {
            "segment": "NSE_EQ", "instrument_type": "EQ", "trading_symbol": "RELIANCE",
            "name": "Reliance", "isin": "INE002A01018", "instrument_key": "NSE_EQ|INE002A01018",
            "lot_size": 1, "tick_size": 5.0,
        },
        {
            "segment": "NSE_EQ", "instrument_type": "EQ", "trading_symbol": "INFY",
            "name": "Infosys", "isin": "INE009A01021", "instrument_key": "NSE_EQ|INE009A01021",
            "lot_size": 1, "tick_size": 0.05,
        },
    ])
    assert rows[0]["tick_size"] == 0.05
    assert rows[1]["tick_size"] == 0.05

    desc = [
        ["2027-01-01T10:30:00+05:30", 105, 106, 104, 105, 1000],
        ["2027-01-01T10:15:00+05:30", 100, 101, 99, 100, 1000],
        ["2027-01-01T10:30:00+05:30", 105.5, 106.5, 104, 105.5, 1200],  # duplicate ts
    ]
    norm = KotakNeoMarketDataProvider._normalize_candles(desc)
    assert len(norm) == 2
    assert norm[0]["ts"] < norm[1]["ts"]
    assert norm[1]["close"] == 105.5

    assert UPSTOX_INTERVALS.get("1h") == "60minute"
    kotak = MagicMock()
    kotak.provider_name.return_value = "KOTAK_NEO_API"
    kotak.is_healthy.return_value = False
    kotak._ensure_rest_client.return_value = False

    now = datetime.now(IST)
    upstox = MagicMock()
    upstox.provider_name.return_value = "UPSTOX_API"
    upstox.is_healthy.return_value = True
    upstox.get_historical_candles.return_value = [
        {"ts": (now - timedelta(hours=2)).isoformat(), "open": 100, "high": 102, "low": 99, "close": 101, "volume": 1000},
        {"ts": now.isoformat(), "open": 101, "high": 103, "low": 100, "close": 102, "volume": 1200},
    ]
    fm = MarketDataFailoverManager(kotak=kotak, upstox=upstox)
    hist = fm.get_historical_candles("RELIANCE", interval="1h", days=10)
    assert hist["data_status"] in ("LIVE", "CACHED")
    assert hist["provider"] == "UPSTOX_API"
    upstox.get_historical_candles.assert_called_once()


def test_validate_candles_recognizes_corporate_split_and_rejects_bad_glitch():
    now = datetime.now(IST)
    split_candles = [
        {"ts": (now - timedelta(days=2)).isoformat(), "open": 2000.0, "high": 2020.0, "low": 1990.0, "close": 2000.0, "volume": 10000},
        {"ts": (now - timedelta(days=1)).isoformat(), "open": 1000.0, "high": 1015.0, "low": 995.0, "close": 1000.0, "volume": 20000},
    ]
    res_split = MarketDataValidator.validate_candles(split_candles)
    assert res_split["valid"] is True
    assert res_split["corporate_actions"] == 1

    glitch_candles = [
        {"ts": (now - timedelta(days=2)).isoformat(), "open": 1000.0, "high": 1010.0, "low": 990.0, "close": 1000.0, "volume": 10000},
        {"ts": (now - timedelta(days=1)).isoformat(), "open": 620.0, "high": 630.0, "low": 610.0, "close": 620.0, "volume": 10000},  # 1.61x non-split jump
    ]
    res_glitch = MarketDataValidator.validate_candles(glitch_candles)
    assert res_glitch["valid"] is False
    assert res_glitch["outliers"] == 1
