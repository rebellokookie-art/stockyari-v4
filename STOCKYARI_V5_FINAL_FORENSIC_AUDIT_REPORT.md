# STOCKYARI V5 — FINAL FORENSIC REPOSITORY AUDIT, IMPLEMENTATION, AND RELEASE VERIFICATION

**Audit Date:** December 22, 2026  
**Target System:** MY STOCK YAARI AI / StockYari V5 (`5.0.0`)  
**Repository:** `https://github.com/rebellokookie-art/stockyari-v4`  
**Base Branch & Commit Audited:** `main` @ `13f4428a6e70ee4534d5f45bfedf8a7abdebb293`  
**Audit Working Branch & Verified Fix Commit:** `audit/v5-forensic-verification` @ `5ffda0e5e82c86a61f9a414762cc449a8c4f545c`  

---

## 1. Executive Summary

StockYari V5 (`5.0.0`) is a **strictly `PAPER_ONLY`** autonomous Indian equities (NSE/BSE) paper-trading platform consisting of a FastAPI backend, an independent APScheduler background worker, a SQLite/PostgreSQL persistence layer with Alembic migrations, and a React/TypeScript PWA packaged for Android via Capacitor 6.

Independent forensic verification confirms that **core safety, `PAPER_ONLY` enforcement, dynamic NSE/BSE instrument discovery, central risk-budget enforcement, Android Keystore secret storage, and PostgreSQL multi-process locking are genuinely implemented and verified**. Live external broker connectivity (Kotak Neo / Upstox), live Telegram delivery, and live cloud deployment (Render / Replit) could not be executed in this sandbox due to absent live credentials and remain **EXTERNAL VERIFICATION REQUIRED**.

During this audit, we identified and fixed **7 concrete defects** (including a multi-threaded `InstrumentMasterService` SQLite `StaticPool` race that caused intermittent test failures, missing `agent_name` attribution on autonomous trades, missing EMA20 trend alignment on macro/regime agents, a Kotak batch-quote `neosymbol` error that could trip the circuit breaker, an after-hours historical bar freshness bug, and misleading `badge-LIVE` / `Connecting...` UI indicators) and added deterministic E2E regression tests (`backend/tests/test_v5_forensic_audit_e2e.py`).

**Final Verdict:** **Functional for local PAPER testing** (and **CI-verified for Android Debug APK installation & E2E against simulated Kotak SDK**), **pending External Broker Data & Deployment Verification** before continuous production PAPER operation.

---

## 2. Exact Branch and Commit Audited

- **Primary branch inspected:** `main` at `13f4428a6e70ee4534d5f45bfedf8a7abdebb293` (*Merge pull request #11 from rebellokookie-art/arena/a6612e79-stockyari-v4*)
- **Open PR inspected:** PR `#7` (`feat/v4.6-critical-audit` -> `feat/v4.6-hardened-completion`, opened Dec 14, 2026) — legacy V4.6 branch superseded by V5 merges (`#8`, `#9`, `#10`, `#11`) into `main`.
- **Audit working branch:** `audit/v5-forensic-verification` at `5ffda0e5e82c86a61f9a414762cc449a8c4f545c` (code & test fixes verified; not merged into `main`).
- **Companion repo inspected:** `rebellokookie-art/stockyari-v4-app` (`main` @ `bef13dd`, contains only `README.md`).

---

## 3. Repository Architecture

- **Backend API (`backend/app/main.py`):** FastAPI service exposing `/api/health`, `/api/market/*`, `/api/scanner/*`, `/api/paper/*`, `/api/risk/*`, `/api/agents/*`, `/api/intelligence/*`, `/api/backtest/*`, `/api/alerts/*`, `/ws/quotes`, and serving `frontend/dist` static assets.
- **Autonomous Worker (`backend/app/worker.py`):** Standalone APScheduler `BlockingScheduler` process running 08:45 IST scrip-master sync, 10s position SL/target monitoring, 60s autonomous central + 10-agent cycles, 15:00 IST intraday square-off, and DB heartbeats (`worker_heartbeats`).
- **Persistence (`backend/app/db/models.py`, `backend/app/portfolio/ledger_store.py`, `backend/alembic/`):** SQLAlchemy 2.0 + Alembic migrations (`0001`–`0005`), supporting SQLite (WAL mode + `BEGIN IMMEDIATE`) and PostgreSQL (`pg_advisory_xact_lock`).
- **Frontend & Android (`frontend/src/`, `frontend/android/`):** Vite 5 + React 18 + TypeScript 5.6 PWA wrapped in Capacitor 6.2.4 (`com.stockyari.v4`, `versionCode 3`, `versionName 5.0.0`) with custom `SecureStoragePlugin.java` (Android Keystore AES-256-GCM).

---

## 4. Feature Inventory

| Feature | Primary Source | API / UI Entry | Persistence | Verification Status |
|---|---|---|---|---|
| `PAPER_ONLY` Execution Guard | `backend/app/config.py`, `backend/app/execution/paper_gateway.py` | All `/api/paper/*`, worker | `ledger_trades` | **Tested E2E** |
| Central Risk Engine | `backend/app/risk/engine.py` | `POST /api/paper/execute`, worker | `ledger_trades`, `agent_state` | **Tested E2E** |
| 10 Independent AI Agents | `backend/app/autonomy/independent_agents.py`, `specialist_agents.py` | `/api/agents/dashboard`, Brain tab | `agent_state`, `ledger_trades` | **Tested in Isolation & Worker Tick** |
| Dynamic Instrument Master | `backend/app/data/instrument_master.py` | `/api/instruments/*`, worker 08:45 sync | `instruments` table | **Tested (KotakServer + Upstox mocks)** |
| Kotak Neo SDK 3.0.14 Provider | `backend/app/data/kotak_neo_provider.py` | `/api/broker/kotak/*`, failover | `agent_state` (pacer) | **Tested vs `KotakServer`; External Unverified** |
| Upstox REST Provider | `backend/app/data/upstox_provider.py` | `/api/broker/upstox/token`, failover | In-memory | **Tested in Isolation; External Unverified** |
| Market Data Failover | `backend/app/data/failover_manager.py` | `/api/market/*`, `/ws/quotes` | `agent_state` | **Tested in Isolation** |
| NSE Holiday Calendar | `backend/app/data/nse_calendar.py` | Worker & Risk Engine | `NSE_HOLIDAYS_JSON` env | **Tested (2025–2026; 2027 circular pending)** |
| Backtest & Walk-Forward | `backend/app/backtest/engine.py` | `POST /api/backtest/run` | None | **Tested in Isolation** |
| Telegram Alerts | `backend/app/alerts/telegram.py` | `/api/alerts/telegram/*`, trade hooks | `telegram_notifications` | **Tested with Mock HTTP; External Unverified** |
| Android PWA + Keystore | `frontend/src/api.ts`, `SecureStoragePlugin.java` | Android APK (`com.stockyari.v4`) | Android Keystore / `SharedPreferences` | **CI Emulator E2E Verified (`13f4428`)** |

---

## 5. Ten-Agent Audit

All 10 agents are registered in `AGENT_PROFILES` (`backend/app/autonomy/independent_agents.py:72-155`) with ₹10,000 isolated virtual wallets each (`portfolio/demo_account.py:20-34`):

1. **`technical_analysis` (Technical Analysis Agent):** Independent confluence scoring (`specialist_agents.py:200-306`) on EMA20/50, Supertrend, RSI14, MACD, VWAP, ADX, RVOL. *Finding:* `use_swing` at `independent_agents.py:405` is gated to `institutional_intelligence`, leaving `EQUITY_SWING` unreachable for this agent.
2. **`options_intelligence` (Options Intelligence Agent):** Computes PCR/IV (`specialist_agents.py:318-368`) and wraps `generate_options_candidates()` (`options_engine.py:125-216`). **Permanently blocked** at `orchestrator.py:302-305` until leg-level MTM and safe exit valuation are implemented.
3. **`order_flow` (Order Flow Agent):** Independent L2 bid/ask depth imbalance (`specialist_agents.py:374-427`). Requires `bid_qty, ask_qty, bid, ask, ltp > 0`.
4. **`institutional_intelligence` (Institutional Intelligence Agent):** Evaluates FII/DII cash net flow (`specialist_agents.py:433-482`) for `EQUITY_SWING`. *Fixed in this audit:* Now requires symbol-level EMA20 trend alignment (`independent_agents.py:499-505`) before opening a position.
5. **`macro_intelligence` (Macro Intelligence Agent):** India VIX + Advance/Decline ratio (`specialist_agents.py:488-534`) + EMA20 alignment. *Limitation:* `advance_decline_ratio` is `None` when `<10` valid symbols exist on a 6-symbol scan page (`orchestrator.py:129-130`), causing it to stay `NEUTRAL` during small scans.
6. **`news_sentiment` (News and Sentiment Agent):** Keyword polarity (`POS_WORDS` vs `NEG_WORDS`, `specialist_agents.py:540-595`) on `ledger.get_market_news(symbol, max_age_hours=72)`.
7. **`market_regime` (Market Regime Agent):** Classifies `MarketRegime` from India VIX + NIFTY change (`specialist_agents.py:601-650`). *Fixed in this audit:* Now requires symbol-level EMA20 trend alignment (`independent_agents.py:499-505`).
8. **`strategy_selection` (Strategy Selection Agent):** Wraps `run_strategy_suite()` (`independent_agents.py:444-463`). Overwrites suite SL/target with generic `1.2 * ATR` / `min_rr`.
9. **`independent_risk_auditor` (Independent Risk Auditor):** Dual role — audits proposals (`specialist_agents.py:700-777`) and trades `run_strategy_suite()` setups gated by `remaining_intraday_options_risk >= 1500.0`.
10. **`trade_review` (Trade Review and Learning Agent):** Wraps `run_strategy_suite()` gated by global closed-trade win rate `>= 35%` (`independent_agents.py:474-484`).

**Dead/Disconnected Modules:** `CentralSupervisor` (`autonomy/supervisor.py`) is instantiated in `main.py:67` but its cycle/error counters are never updated by `worker.py`; `SelfLearningEngine` (`learning/self_improve.py`) is instantiated in `orchestrator.py:90` but never invoked.

---

## 6. Market Data Audit

- **Dynamic Universe:** `InstrumentMasterService.sync_all()` (`instrument_master.py:778-851`) ingests `nse_cm`, `nse_fo`, `bse_cm`, `bse_fo` with no hardcoded 12-stock limit. `worker.py` paginates 60 symbols/cycle via `scan_cursor`; the 10 agents paginate 6 symbols/cycle.
- **Residual Hardcoded List:** `DEFAULT_UNIVERSE` (16 symbols, `failover_manager.py:51`) is still used for `/api/market/quotes` (when `symbols` omitted), `/api/intelligence/overview`, and `/ws/quotes` default stream.
- **Freshness & Timezones:** `MarketDataRecord.executable_at(..., max_age=15)` enforces the 15s staleness gate. Legacy `app/data/providers.py` still uses `datetime.utcnow()` (4 deprecation warnings).
- **Bugs Found & Fixed:**
  - `InstrumentMasterService.get_instrument` lacked thread locking on `:memory:` SQLite `StaticPool`, causing intermittent `400 Invalid neosymbol` failures under `ThreadPoolExecutor` (fixed with `threading.RLock()`).
  - `KotakNeoMarketDataProvider.get_quotes_batch` did not classify `"neosymbol"` errors as `SymbolUnavailable`, allowing bad symbols to trip the 60s circuit breaker (fixed).
  - `MarketDataFailoverManager._bars_are_current` returned `True` unconditionally outside market hours (fixed to require 5-day recency).
- **Unresolved Data Gaps:** `MarketDataValidator` (`failover_manager.py:76`) is instantiated but never called; Upstox option chains and Kotak expiries can be labeled `"LIVE"` without an upstream timestamp check; `market_intelligence.py:128, 240, 437` has status-labeling approximations for FII/DII, news, and `DELAYED` breadth.

---

## 7. Quantitative Logic Audit

- **Indicators (`strategies/indicators.py`):** `rsi()` uses SMA instead of Wilder's smoothing; `adx()` computes single-window DX; `supertrend()` uses a stateless single-bar check; `vwap()` is a 20-bar rolling VWAP rather than session-anchored (09:15 IST).
- **Backtest Engine (`backtest/engine.py`):** Strictly causal (no look-ahead bias: evaluates `candles[:i+1]`, enters at `candles[i+1]["open"]`, checks SL before target). However, `features` omits `"timeframe"`, allowing 5m/15m/1d strategies to fire on the same bar series, and `backtest/engine.py:227` overwrites strategy targets with `2.2 * risk_delta`.
- **Execution Friction (`execution/paper_gateway.py`):** `orchestrator.py:331` calls `execute_paper_order` with `displayed_qty` (IOC partial fill) but without `realistic_simulation=True`, so autonomous paper entries fill at `q.ltp` (`slippage_bps=0.0`), while exit P&L (`india_charges.py`) deducts statutory charges + 5 bps slippage.
- **Options (`options_engine.py`, `options_payoff.py`):** 0-DTE is clamped to `max(1, days)`; `options_payoff.py` supports 2-strike vertical spreads.

---

## 8. Risk Engine Audit

- **Enforced Limits (`config.py:6-25`, `risk/engine.py:88-225`, `ledger_store.py:158-181`):**
  - `EXECUTION_MODE = "PAPER_ONLY"` (frozen dataclass, fail-closed across risk, gateway, orchestrator, auditor).
  - Combined Intraday & Options daily risk budget: **₹3,000** (warning at **₹2,400**; used risk is **not** released on intraday closure).
  - Daily Loss Lock at **₹3,000** realized + unrealized loss; 3-consecutive-loss cooldown.
  - Swing risk: **₹3,000** per trade and aggregate; minimum **1:2** R:R (`SWING_MIN_RR = 2.0`).
  - Position caps: 5 intraday, 3 swing, 1 per stock, 2 per sector (for symbols in `SECTOR_MAP`).
  - Entry cutoff **14:50 IST**, intraday square-off **15:00 IST**, NSE holiday block (`nse_calendar.py`).
- **Gaps Identified:**
  1. `SWING_MAX_RR` (`3.0`) in `config.py:14` is not enforced in `risk/engine.py:207-209`.
  2. Intraday minimum R:R is checked per-agent (`1.5`–`2.0`), not in `DeterministicRiskEngine` for manual `/api/paper/execute`.
  3. Symbols absent from `SECTOR_MAP` default to `"UNKNOWN"` and bypass the 2-per-sector cap (`risk/engine.py:279-283`).
  4. `force_square_off_intraday` skips positions if no fresh (`<=15s`) quote is available at 15:00 IST; those `OPEN` intraday positions conservatively continue to count against active intraday risk until closed.
  5. Dead risk modules: `app/risk/risk_engine.py` and `app/risk/reservations.py` are unused in production (only tested in legacy unit tests).

---

## 9. Android Audit

- **Real Backend Connection:** `frontend/src/api.ts` and `App.tsx` connect directly to FastAPI REST + `/ws/quotes` with no local mock trading fallback. `quotePrice()` (`market.js:1-5`) displays `'—'` for missing/invalid/stale quotes.
- **Security & Storage:** `SecureStoragePlugin.java` uses `AndroidKeyStore` AES-256-GCM (`stockyari_v5_keystore_aes_key`) with fresh IVs and `MODE_PRIVATE` `SharedPreferences`; `android:allowBackup="false"`; `android:usesCleartextTraffic="false"` with `network_security_config.xml` allowing HTTP only for `localhost`, `127.0.0.1`, and `10.0.2.2`.
- **Metadata:** `applicationId "com.stockyari.v4"`, `versionCode 3`, `versionName "5.0.0"`, `app_name "StockYari V5"`, signed by `frontend/android/app/debug.keystore` (`SHA-256: 7893cb76acedbfe97b45007f29f3475db606f5385303922a0c497cdfd1fdad07`).
- **UI Fixes Applied:** Fixed misleading hardcoded `badge-LIVE` on Watch tab Market Breadth (`App.tsx:840`), `IntelligenceView.tsx:77` (`Confidence 0%`), and `"Connecting... · Polling"` when disconnected (`App.tsx:606`).

---

## 10. Backend Audit

- **Auth & CORS:** `security.py` uses `hmac.compare_digest` on `X-Stockyari-API-Key` and fails closed in production if `STOCKYARI_API_KEY` is unset. `/ws/quotes` disables query-param `api_key` in production. Explicit CORS origin allowlist (no `*`).
- **Split-Process Limitation:** `main.py:65` instantiates its own `MarketDataFailoverManager`, so `/api/broker/kotak/login` and `/api/broker/upstox/token` update the web process's in-memory session, not the separate worker process.
- **Concurrency:** `partial_close_trade_by_id` computes quantities in Python before calling `save_trade()`, which only checks `status != "OPEN"`, leaving a narrow race on concurrent partial closes.

---

## 11. Database Audit

- **PostgreSQL 16 Verified:** All 5 tests in `tests/test_v5_postgres.py` passed against a live PostgreSQL 16 Docker container (`web first`, `worker first`, `together` startup ordering, cross-process `pg_advisory_xact_lock` symbol/slot exclusion, and repeated instrument sync).
- **Alembic Migrations:** `0001`–`0005` use `sa.inspect(bind)` idempotency guards and `pg_advisory_xact_lock`. Note: `TradeModel` does not have a dedicated `agent_name` column; agent attribution is persisted in `trade_context["agent_name"]`.

---

## 12. Broker Audit

- **Kotak Neo (`kotak_neo_provider.py`):** Verified against local `KotakServer` HTTP/SDK test harness (`test_v5_kotak_sdk_session.py`, `test_kotak_neo_sdk_3_0_14.py`, `test_v5_kotak_scrip_master.py`). `KotakSFeedClient` WebSocket is tested in isolation but not wired into `worker.py`/`main.py` at runtime.
- **Upstox (`upstox_provider.py`):** Verified with unit/mock tests.
- **External Live Verification:** **EXTERNAL VERIFICATION REQUIRED** (no live Kotak Neo or Upstox credentials present in sandbox).

---

## 13. Telegram Audit

- **Implementation (`alerts/telegram.py`):** Retry with backoff (3 attempts on 5xx/network, no retry on 4xx), DB-backed deduplication (`telegram_notifications`), and token redaction (`_mask_secret()`, `httpx` logger at `WARNING`).
- **External Live Verification:** **EXTERNAL VERIFICATION REQUIRED** (no live Telegram bot token/chat ID in sandbox).

---

## 14. Security Findings

- **Passed:** `PAPER_ONLY` immutable; zero order-placement routes/methods; production API key fail-closed; `hmac.compare_digest`; Android Keystore AES-256-GCM; `allowBackup="false"`; HTTPS enforced for remote origins; no secrets in logs or repo.
- **Minor Hardening Opportunities:** `POST /api/settings` (`main.py:818`) accepts arbitrary dict keys without allowlist; `POST /api/risk/emergency-stop` (`main.py:1181`) takes an unbounded `reason` query string; `GET /api/market/quotes` (`main.py:369`) does not cap comma-separated symbol count.

---

## 15. Deployment Findings

- **Render (`render.yaml`):** Configures PostgreSQL (`stockyari-db`), Web (`stockyari-backend`), and independent Worker (`stockyari-autonomous-worker`). Optional AI/CORS env vars (`GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `STOCKYARI_CORS_ORIGINS`) must be added manually in Render if used.
- **Replit (`.replit`, `start_replit.sh`):** Reserved VM (`deploymentTarget = "vm"`) running `alembic upgrade head`, background worker restart loop, and `uvicorn`.
- **Live Cloud Deployment:** **EXTERNAL VERIFICATION REQUIRED** (not deployed in this sandbox).

---

## 16. Test Results (Reproducible Evidence)

| Suite / Check | Command / Source | Result | Scope & Notes |
|---|---|---|---|
| Python Compile | `python3 -m compileall -q app` | **PASSED** (exit 0) | `5ffda0e` (local) |
| Backend `unittest` | `PYTHONPATH=. python -m unittest discover -s tests -q` | **84/84 PASSED** | `5ffda0e` (local) |
| Backend `pytest` + PostgreSQL 16 | `TEST_POSTGRES_URL=... pytest -q` | **265/265 PASSED (0 failed, 0 skipped)** | `5ffda0e` (local + Postgres 16 Docker) |
| E2E Forensic Audit Suite | `pytest tests/test_v5_forensic_audit_e2e.py -v` | **5/5 PASSED** | `5ffda0e` (local) |
| Frontend Unit Tests | `npm test` (`node --test tests/*.test.js`) | **7/7 PASSED** | `5ffda0e` (local) |
| TypeScript & Vite Build | `npx tsc --noEmit && npm run build` | **PASSED** | `5ffda0e` (local) |
| Android Unit & Emulator E2E + APK | GitHub Actions Run `#50999624400` | **PASSED** (all 4 jobs) | `13f4428` (`main` CI) — local Gradle blocked by Maven Central HTTP 429 |

---

## 17. APK Verification

- **Local Build Status:** **BLOCKED in sandbox** (`./gradlew testDebugUnitTest` failed with `HTTP 429 Too Many Requests` from `repo.maven.apache.org`).
- **CI-Verified APK (`13f4428`):** Built and verified in GitHub Actions Run `#50999624400`:
  - **GitHub Release:** `v5.0.0-latest` (`StockYari V5 Debug APK (Latest)`, published `2026-12-22T07:30:55Z`)
  - **Package / Version:** `com.stockyari.v4`, `versionCode='3'`, `versionName='5.0.0'`, label `'StockYari V5'`
  - **Signing Certificate SHA-256:** `7893cb76acedbfe97b45007f29f3475db606f5385303922a0c497cdfd1fdad07`
  - **Emulator E2E:** Passed on Android 14 (API 34) including V4->V5 upgrade and `AppEndToEndTest`.

---

## 18. Implemented Features
- Strict `PAPER_ONLY` execution across config, risk engine, paper gateway, orchestrator, and API.
- Central ₹3,000 intraday/options daily risk budget (₹2,400 warning), ₹3,000 swing cap, 14:50 IST cutoff, 15:00 IST square-off, 3-loss streak lock, and restart persistence.
- Dynamic NSE/BSE instrument master (`nse_cm`, `nse_fo`, `bse_cm`, `bse_fo`) with pagination.
- 10 independent agent profiles with ₹10,000 isolated wallets and circuit breakers.
- Android Capacitor app with AES-256-GCM Keystore auth storage and HTTPS enforcement.

## 19. Incomplete Features
- **Options Paper Execution:** Intentionally blocked (`orchestrator.py:302-305`) until leg-level MTM and safe exit valuation are implemented.
- **2027 NSE Holiday Calendar:** NSE has not yet published the official 2027 holiday circular as of Dec 22, 2026 (`nse_calendar.py` safely blocks unverified years).
- **Kotak `SFeedWebSocket` Runtime Wiring:** `KotakSFeedClient` is implemented and unit-tested, not wired into `worker.py` / `main.py` live loops.
- **`MarketDataValidator` Integration:** Instantiated in `failover_manager.py:76` but not called in the quote/candle path.

## 20. Broken Features (Status Before vs After Fixes)
- **Fixed on `audit/v5-forensic-verification` (`5ffda0e`):**
  1. `InstrumentMasterService.get_instrument` thread-safety race on `:memory:` SQLite `StaticPool`.
  2. Autonomous trade `agent_name` hardcoded as `"Strategy Agent"` instead of `trade_context["agent_name"]`.
  3. `institutional_intelligence` & `market_regime` trading scan-page symbols without EMA20 trend confirmation.
  4. `KotakNeoMarketDataProvider.get_quotes_batch` tripping circuit breaker on `neosymbol` faults.
  5. `_bars_are_current` labeling months-old candles `"LIVE"` after hours.
  6. Misleading `badge-LIVE` / `"Connecting..."` UI indicators in `App.tsx` and `IntelligenceView.tsx`.
  7. `.gitignore` missing `*.db-shm` and `*.db-wal`.

## 21. External Verification Required
1. Live Kotak Neo consumer-key REST + TOTP/MPIN + SFeedWebSocket against real market hours.
2. Live Upstox REST v2/v3 quotes, historical candles, and option chain.
3. Live Telegram bot notification delivery.
4. Render / Replit production deployment & 24h independent worker liveness.
5. Physical Android device installation & E2E verification against deployed HTTPS backend.

## 22. Fixed Issues (Commit `5ffda0e`)
- `backend/app/data/instrument_master.py`: Added `threading.RLock()` around `has_instruments()` and `get_instrument()`.
- `backend/app/autonomy/orchestrator.py`: Preserved `trade_context["agent_name"]` on persisted trades.
- `backend/app/autonomy/independent_agents.py`: Added EMA20 trend-alignment check for `institutional_intelligence` and `market_regime`.
- `backend/app/data/kotak_neo_provider.py`: Classified `"neosymbol"` errors in `get_quotes_batch` as `SymbolUnavailable` without tripping circuit breaker.
- `backend/app/data/failover_manager.py`: Required 5-day recency in `_bars_are_current` outside market hours.
- `frontend/src/App.tsx` & `frontend/src/components/IntelligenceView.tsx`: Fixed status badge classes and offline topbar text.
- `.gitignore`: Added `*.db-shm` and `*.db-wal`.
- `backend/tests/test_v5_forensic_audit_e2e.py`: Added 5 deterministic E2E & regression tests.

## 23. Unresolved Issues
- `SWING_MAX_RR` (`3.0`) defined in `config.py` is not enforced in `risk/engine.py`.
- `SECTOR_MAP` is static (~90 large caps); other NSE/BSE stocks default to `"UNKNOWN"` and bypass the 2-per-sector limit.
- `CentralSupervisor` and `SelfLearningEngine` remain dead/disconnected in `worker.py` / `orchestrator.py`.
- `backtest/engine.py` omits `"timeframe"` in `features` and overrides strategy targets with `2.2 * risk_delta`.
- `providers.py` uses deprecated `datetime.utcnow()`.
- `MacroIntelligenceAgent` returns `NEUTRAL` on 6-symbol scan pages (`<10` symbols -> `advance_decline_ratio = None`).

## 24. Remaining Work
1. Wire `MarketDataValidator` into `MarketDataFailoverManager` and add timestamp checks to Upstox option chains / Kotak expiries.
2. Add a top-level `agent_name` column (Alembic `0006`) or clean up unused `risk_engine.py` / `reservations.py` / `CentralSupervisor` / `SelfLearningEngine`.
3. Update `nse_calendar.py` (or `NSE_HOLIDAYS_JSON`) as soon as NSE publishes the official 2027 holiday circular.
4. Close stale PR `#7` (`feat/v4.6-critical-audit`) and merge `audit/v5-forensic-verification` after review.
5. Run External Verification checklist (live broker, Telegram, Render/Replit deploy, physical Android APK).

## 25. Prioritized Release Blockers
- **P0 (External):** Official 2027 NSE holiday circular must be configured before Jan 1, 2027 (otherwise trading is safely blocked).
- **P0 (External):** Live Kotak Neo / Upstox read-only market-data verification and Render/Replit deployment verification.
- **P1 (Code):** Wire `MarketDataValidator` and fix `backtest/engine.py` `"timeframe"` propagation.
- **P2 (Hygiene):** Close stale PR `#7`, remove duplicate root config files (`env.example`, `gitignore`, `replit`), and clean up dead risk/supervisor modules.

## 26. Exact Final Commit
- **Audit Fix Commit:** `5ffda0e5e82c86a61f9a414762cc449a8c4f545c` on branch `audit/v5-forensic-verification` (not merged to `main`).

## 27. Exact APK Artifact Location
- **GitHub Release (CI-built from `13f4428`):** `https://github.com/rebellokookie-art/stockyari-v4/releases/tag/v5.0.0-latest` (`StockYari_V5_Debug.apk`)
- **Local Gradle Build:** Blocked in this VM by Maven Central HTTP 429; re-trigger CI on `audit/v5-forensic-verification` (via PR) to produce an updated APK artifact from `5ffda0e`.

## 28. Manual Android Testing Instructions
1. Download `StockYari_V5_Debug.apk` from GitHub Release `v5.0.0-latest` (or from the PR CI artifact once pushed) and install via `adb install -r StockYari_V5_Debug.apk` (verifies V4->V5 in-place upgrade on `com.stockyari.v4`).
2. Open **Settings** in the app, enter your deployed `https://...` backend URL and `STOCKYARI_API_KEY`, and tap **Save**. Confirm `http://` non-local URLs are rejected.
3. Verify the topbar shows your active data provider and `Connected` (WebSocket) rather than `Disconnected`.
4. Trigger a manual paper trade on Watch/Trade tab, verify it appears in Positions & Risk Dashboard with ₹3,000 budget tracking, kill and relaunch the app, and confirm state persists via backend + Keystore.

---

## 29. Feature-by-Feature Status Matrix

| Feature | Code Exists | Functional | Tested | E2E Verified | External Verified | Remaining Work |
|---|---|---|---|---|---|---|
| `PAPER_ONLY` Enforcement | Yes | Yes | Yes (`unittest` + `pytest`) | Yes | N/A (Local/Code) | None |
| Central Risk Engine (₹3,000 cap) | Yes | Yes | Yes | Yes | N/A | Enforce `SWING_MAX_RR`, dynamic sectors |
| 10 Independent Agents | Yes | Partial (8/10 active, 1 blocked, 1 breadth-gated) | Yes | Partial | No | Fix `MacroIntelligence` breadth & `use_swing` |
| Dynamic NSE/BSE Universe | Yes | Yes | Yes (`KotakServer`) | Yes (Simulated) | No | Verify live scrip master download |
| Kotak Neo SDK 3.0.14 | Yes | Yes (REST/2FA) | Yes (`KotakServer`) | Yes (Simulated) | **No** | Verify live credentials & wire `SFeedWebSocket` |
| Upstox Provider & Failover | Yes | Yes | Yes (Mocked) | No | **No** | Wire `MarketDataValidator` & live token test |
| PostgreSQL + Alembic | Yes | Yes | Yes (Postgres 16) | Yes | **No** | Verify on Render Postgres |
| Independent Worker | Yes | Yes | Yes | Partial (Single-tick) | **No** | Verify 24h Render/Replit worker liveness |
| Telegram Alerts | Yes | Yes | Yes (Mocked HTTP) | No | **No** | Verify live bot token & chat ID |
| Android APK + Keystore | Yes | Yes | Yes (CI Unit + Emulator) | Yes (CI `13f4428`) | **No** | Physical phone test vs deployed HTTPS API |
| Options Paper Trading | Partial | **No (Blocked)** | Partial | No | No | Implement leg-level MTM & safe exit pricing |
| 2027 NSE Holiday Calendar | Yes (Framework) | Blocked for 2027 | Yes (2025–2026) | N/A | **No** | Add official 2027 NSE circular dates |

---

## Final Verdict

**Verdict: FUNCTIONAL FOR LOCAL PAPER TESTING (with CI-verified Android Debug APK); NOT YET READY FOR CONTINUOUS PRODUCTION PAPER OPERATION.**

All core safety invariants (`PAPER_ONLY`, ₹3,000 risk limits, fail-closed production auth, Android Keystore encryption, and PostgreSQL multi-process locking) are verified by passing automated tests (`84/84 unittest`, `265/265 pytest` with PostgreSQL 16, `7/7` frontend tests, `tsc`, and `vite build`). However, live external broker data (Kotak Neo / Upstox), live Telegram delivery, live Render/Replit deployment, physical Android device testing, and the official 2027 NSE holiday circular remain unverified externally and are required before continuous production PAPER operation.
