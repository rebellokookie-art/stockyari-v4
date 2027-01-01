# STOCKYARI V5.2 — BROKER, MARKET DATA & SCANNER REPORT

**Branch:** `feat/v5.2-core-engine-completion`  
**Execution Mode:** `STRICT PAPER_ONLY`

---

## 1. Live Connectivity Distinction

- **Kotak Neo Live Credentials:** `LIVE_AUTHENTICATION_NOT_VERIFIED` — no live broker credentials (`KOTAK_CONSUMER_KEY`, `KOTAK_MOBILE_NUMBER`, `KOTAK_UCC`, `KOTAK_MPIN`, `KOTAK_TOTP_SECRET`) or `UPSTOX_ACCESS_TOKEN` are present in this sandbox environment. Zero real orders were or can be placed.
- **Verified Integration & Failover Behavior:** Verified deterministically via unit tests, local mock Kotak 2FA/REST server (`tests/kotak_server.py`), and `SimulatedMarket` (`tests/market_sim.py`).

---

## 2. Market Data & Provider Fixes Implemented

1. **Quote Freshness & NaN/Inf Validation (`backend/app/data/data_validator.py`, `failover_manager.py`):**
   - `MarketDataValidator.validate_quote` now rejects `NaN`/`Inf` in `ltp`/`bid`/`ask` and checks `received_timestamp` age against `now_ist` instead of trusting self-stamped payload timestamps.
   - `MarketDataFailoverManager.get_quote` and `get_quotes_batch` compare freshness against post-fetch receipt time `(now_ist or datetime.now(IST))` (`check_now` / `now_ist`), preventing hours-old quotes from remaining `LIVE` while demoting `<=300s` stale quotes cleanly to `CACHED` and `>300s` to `UNAVAILABLE`.
2. **Corporate Action Spike Handling (`backend/app/data/data_validator.py`):**
   - Added `_looks_like_corporate_action` in `validate_candles` recognizing downward close transitions matching standard Indian split/bonus ratios `(1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 10.0)` within 5% tolerance instead of falsely flagging valid corporate adjustments as bad ticks.
3. **Kotak Neo Provider Hardening (`backend/app/data/kotak_neo_provider.py`):**
   - Chronologically sorted and deduplicated candles in `_normalize_candles`.
   - Enforced `exchange_timestamp <= 600s` and `math.isfinite` in `_cached_or_unavailable`.
   - Rejected non-finite LTP and crossed `bid > ask` messages in `KotakSFeedClient.handle_feed_message`.
4. **Upstox Normalisation & Option-Chain Labelling (`backend/app/data/instrument_master.py`, `failover_manager.py`):**
   - Normalized Upstox paise tick sizes (`tick_size >= 1.0` divided by `100.0`) in `InstrumentMasterService.parse_upstox_records`.
   - Added `"1h": "60minute"` and `"60m": "60minute"` mappings to `UPSTOX_INTERVALS`.
   - Fixed `_normalize_live_chain` and `get_option_chain` so timestamp-less Upstox `list` payloads default to `DELAYED` (never mislabelled `LIVE` unless a fresh timestamp is supplied).
5. **Cross-Process Encrypted Broker Session Sharing (`backend/app/security.py`, `ledger_store.py`, `failover_manager.py`):**
   - Persisted Kotak & Upstox session tokens across API and Worker processes using HMAC-authenticated encrypted envelopes (`encrypt_session_payload` / `decrypt_session_payload`).

---

## 3. Dynamic Market Scanner & Worker Resilience (`backend/app/worker.py`, `strategies/stock_scanner.py`)

1. **Today-Session Opening Range (`_today_opening_range`):** Filtered 5m/15m candles by today's IST session date instead of taking the oldest bars of the 10-day lookback (`highs[:3]`).
2. **Eliminated Duplicate 15m History Fetches:** Reused `prefetched_candles` from `build_scanner_candidates` inside `publish_scanner_snapshot` (`failover.get_historical_candles` call count = 0 inside snapshot publishing when prefetched).
3. **Per-Source Delivery Tracking:** Replaced the global `broker_has_delivery_data` boolean with `delivery_unsupported_sources` keyed by provider/source so one source lacking delivery data does not suppress swing scans on feeds that provide it, while still protecting rate-limit budgets.
4. **Scan Cycle Observability (`scan_metrics`):** Recorded `scan_started_at`, `scan_ended_at`, `scan_duration_ms`, `symbols_evaluated`, `symbols_skipped`, `signals_generated`, `scan_errors`, `data_source`, `data_status`, and `data_freshness_max_delay_sec` on every tick and in `scanner_snapshot`.
5. **Singleton Worker Lease & Scheduler Misfire Config:** Acquired and renewed `ledger.try_acquire_worker_lease("stockyari-worker", worker_id, ttl_seconds=120)` in `run_worker_forever`, configured `BlockingScheduler(..., job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 30})`, and released the lease cleanly on shutdown.
6. **Large-Universe Rate-Limited Prioritisation:** Verified `StockScannerAgent.scan_full_market` across 150 seeded NSE equities prioritising liquid/F&O instruments strictly within `max_candle_fetches=15` (`16` total historical fetches including benchmark).

---

## 4. Test Results Observed

- `tests/test_v52_broker_and_data.py`: **5 passed in 0.63s**
- `tests/test_v52_scanner_worker.py` + `tests/test_v5_worker.py` + `tests/test_dynamic_instruments_and_scanner.py` + `tests/test_v4_1_options_calendar_alerts.py` + `tests/test_worker_market_inputs.py`: **37 passed in 8.14s**
- `tests/test_v5_complete.py` + `tests/test_v44_v46_master.py` + `tests/test_v52_scanner_worker.py`: **19 passed in 4.09s**
