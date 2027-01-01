from __future__ import annotations

import os
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

from app.autonomy.orchestrator import AutonomousOrchestrator
from app.data.instrument_master import InstrumentMasterService
from app.models.schemas import DataStatus, MarketDataRecord, MarketRegime
from app.portfolio.ledger_store import PersistentLedgerStore
from app.strategies.stock_scanner import StockScannerAgent
from app.worker import (
    _today_opening_range,
    build_scanner_candidates,
    publish_scanner_snapshot,
    run_single_worker_tick,
    run_worker_forever,
)

IST = ZoneInfo("Asia/Kolkata")


def _candles_for_day(day: datetime, base: float = 100.0, count: int = 25, with_delivery: bool = False) -> list[dict]:
    rows = []
    px = base
    for i in range(count):
        ts = (day + timedelta(minutes=5 * i)).isoformat()
        row = {
            "timestamp": ts,
            "open": round(px, 2),
            "high": round(px + 2.0, 2),
            "low": round(px - 1.5, 2),
            "close": round(px + 1.0, 2),
            "volume": 200_000 + i * 5_000,
        }
        if with_delivery:
            row["delivery_pct"] = 64.0
        rows.append(row)
        px += 1.0
    return rows


def test_today_opening_range_ignores_yesterday_candles():
    now = datetime(2026, 4, 15, 11, 0, tzinfo=IST)
    yesterday = datetime(2026, 4, 14, 9, 15, tzinfo=IST)
    today_open = datetime(2026, 4, 15, 9, 15, tzinfo=IST)
    candles = [
        {"timestamp": (yesterday + timedelta(minutes=5 * i)).isoformat(), "open": 500.0, "high": 599.0, "low": 400.0, "close": 510.0, "volume": 1000}
        for i in range(5)
    ] + [
        {"timestamp": (today_open + timedelta(minutes=5 * i)).isoformat(), "open": 100.0, "high": 105.0 + i, "low": 98.0 - i, "close": 104.0, "volume": 2000}
        for i in range(5)
    ]
    or_high, or_low = _today_opening_range(candles, now)
    assert or_high == 107.0  # first 3 bars of today: 105, 106, 107
    assert or_low == 96.0    # first 3 bars of today: 98, 97, 96


def test_publish_scanner_snapshot_reuses_prefetched_candles(tmp_path):
    now = datetime(2026, 4, 15, 11, 15, tzinfo=IST)
    ledger = PersistentLedgerStore(str(tmp_path / "ledger.db"))
    orch = AutonomousOrchestrator(ledger)
    failover = MagicMock()
    failover.get_historical_candles.side_effect = AssertionError("Duplicate candle fetch triggered despite prefetch!")

    q = MarketDataRecord("RELIANCE", 2500.0, "KOTAK_NEO_API", now - timedelta(seconds=2), now, DataStatus.LIVE)
    candles = _candles_for_day(datetime(2026, 4, 15, 9, 15, tzinfo=IST), base=2450.0, count=25)
    prefetched = {"RELIANCE": {"data_status": "LIVE", "interval": "15m", "candles": candles}}
    rows = [{"symbol": "RELIANCE", "scanned_at": now.isoformat()}]

    publish_scanner_snapshot(
        orch, failover, {"RELIANCE": q}, rows, now,
        prefetched_candles=prefetched,
        scan_metrics={"symbols_evaluated": 1, "scan_duration_ms": 12.5},
    )
    snap = ledger.load_state("scanner_snapshot")
    assert snap is not None
    assert snap["scan_metrics"]["symbols_evaluated"] == 1
    assert failover.get_historical_candles.call_count == 0


def test_per_source_delivery_tracking_does_not_block_other_sources(tmp_path):
    now = datetime(2026, 4, 15, 11, 15, tzinfo=IST)
    q_nodel = MarketDataRecord("AAA", 120.0, "KOTAK_NEO_API", now, now, DataStatus.LIVE, change_pct=5.0)
    q_deliv = MarketDataRecord("BBB", 240.0, "UPSTOX_API", now, now, DataStatus.LIVE, change_pct=1.0)

    c15 = _candles_for_day(datetime(2026, 4, 15, 9, 15, tzinfo=IST), base=100.0, count=25)
    c1d_nodel = _candles_for_day(datetime(2026, 3, 1, 9, 15, tzinfo=IST), base=90.0, count=30, with_delivery=False)
    c1d_deliv = _candles_for_day(datetime(2026, 3, 1, 9, 15, tzinfo=IST), base=200.0, count=30, with_delivery=True)

    daily_calls = []

    class MultiSourceFailover:
        instrument_master = None

        def get_historical_candles(self, sym, interval="15m", days=10):
            if interval == "1d":
                daily_calls.append(sym)
                if sym == "NIFTY":
                    return {"data_status": "LIVE", "interval": "1d", "candles": c1d_deliv}
                if sym == "AAA":
                    return {"data_status": "LIVE", "interval": "1d", "source": "KOTAK_NEO_API", "candles": c1d_nodel}
                return {"data_status": "LIVE", "interval": "1d", "source": "UPSTOX_API", "candles": c1d_deliv}
            return {"data_status": "LIVE", "interval": "15m", "candles": c15}

        def get_option_chain(self, sym):
            return {"data_status": "DEMO_SAMPLE", "chain": []}

    with patch("app.worker.evaluate_swing_setup", return_value=None):
        build_scanner_candidates({"AAA": q_nodel, "BBB": q_deliv}, MultiSourceFailover(), now_ist=now)
    assert "BBB" in daily_calls


def test_run_single_worker_tick_records_scan_metrics(tmp_path):
    now = datetime(2026, 4, 15, 11, 0, tzinfo=IST)
    ledger = PersistentLedgerStore(str(tmp_path / "ledger.db"))
    orch = AutonomousOrchestrator(ledger)

    failover = MagicMock()
    failover.instrument_master = None
    failover.active_provider = "KOTAK_NEO_API"
    failover.active_data_status = "LIVE"
    failover.get_active_universe.return_value = ["RELIANCE"]
    q_live = lambda s, p: MarketDataRecord(s, p, "KOTAK_NEO_API", now - timedelta(seconds=2), now, DataStatus.LIVE, change_pct=1.2)
    failover.get_quotes_batch.return_value = {
        "NIFTY": q_live("NIFTY", 22500.0),
        "BANKNIFTY": q_live("BANKNIFTY", 48200.0),
        "INDIAVIX": q_live("INDIAVIX", 13.5),
        "RELIANCE": q_live("RELIANCE", 2500.0),
    }
    failover.get_historical_candles.return_value = {
        "data_status": "LIVE",
        "interval": "15m",
        "candles": _candles_for_day(datetime(2026, 4, 15, 9, 15, tzinfo=IST), base=2450.0, count=25),
    }
    failover.get_option_chain.return_value = {"data_status": "DEMO_SAMPLE", "chain": []}

    summary = run_single_worker_tick(orch, failover, now_ist=now)
    metrics = summary["scan_metrics"]
    assert metrics["scan_started_at"]
    assert metrics["scan_ended_at"]
    assert metrics["scan_duration_ms"] >= 0.0
    assert metrics["symbols_evaluated"] >= 1
    assert metrics["data_source"] == "KOTAK_NEO_API"
    assert metrics["scan_errors"] == []


def test_worker_singleton_lease_prevents_duplicate_worker(tmp_path, monkeypatch):
    db = str(tmp_path / "lease.db")
    monkeypatch.setenv("SQLITE_PATH", db)
    ledger = PersistentLedgerStore(db)
    assert ledger.try_acquire_worker_lease("stockyari-worker", "other-worker:999", ttl_seconds=120) is True

    # Starting a second worker instance must exit immediately before creating scheduler
    with patch("app.worker.BlockingScheduler", side_effect=AssertionError("Should not start duplicate scheduler!")):
        run_worker_forever(poll_seconds=30)

    ledger.release_worker_lease("stockyari-worker", "other-worker:999")
    assert ledger.try_acquire_worker_lease("stockyari-worker", "new-worker:1000", ttl_seconds=120) is True


def test_dynamic_scanner_universe_liquidity_prioritization_and_rate_limit(tmp_path):
    now = datetime(2026, 4, 15, 11, 0, tzinfo=IST)
    ledger = PersistentLedgerStore(str(tmp_path / "univ.db"))
    svc = InstrumentMasterService(ledger.SessionLocal)
    records = [
        {
            "exchange": "NSE",
            "exchange_segment": "nse_cm",
            "instrument_type": "EQUITY",
            "trading_symbol": f"STK{i:03d}",
            "company_name": f"Stock {i}",
            "has_fno": i < 20,
            "lot_size": 1,
            "tick_size": 0.05,
        }
        for i in range(150)
    ]
    svc.ingest_segment_records(records, "nse_cm", "KOTAK_NEO_API", now_ist=now)

    candles = _candles_for_day(datetime(2026, 4, 15, 9, 15, tzinfo=IST), base=100.0, count=25)
    quotes = {
        f"STK{i:03d}": MarketDataRecord(
            f"STK{i:03d}", 500.0 + i, "KOTAK_NEO_API", now - timedelta(seconds=1), now,
            DataStatus.LIVE, volume=1_000_000 if i < 20 else 1_000,
        )
        for i in range(150)
    }

    hist_calls = []

    class BoundedFailover:
        def get_quotes_batch(self, syms, allow_demo_preview=False, batch_size=50):
            return {s: quotes[s] for s in syms if s in quotes}

        def get_historical_candles(self, sym, interval="15m", days=10, allow_demo_preview=False):
            hist_calls.append(sym)
            return {"data_status": "LIVE", "interval": interval, "candles": candles}

    res = StockScannerAgent().scan_full_market(
        instrument_master=svc, failover=BoundedFailover(), max_candle_fetches=15, now_ist=now
    )
    assert res["total_universe"] == 150
    assert res["candidates_evaluated"] == 15
    # Benchmark NIFTY + 15 prioritized candidates = 16 historical fetches (respecting broker cap)
    assert len(hist_calls) == 16
    assert all(sym.startswith("STK0") and int(sym[3:]) < 20 for sym in hist_calls if sym != "NIFTY")
