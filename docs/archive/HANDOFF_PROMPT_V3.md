> **Archived.** Describes V3.0 and no longer matches the code. See [README](../../README.md) and [CHANGELOG](../../CHANGELOG.md) for V5.

# HANDOFF PROMPT: COMPLETE MY STOCK YAARI AI (STOCKYARI) V3.0 (75% -> 100%)

This ZIP contains the current V3.0 codebase for **MY STOCK YAARI AI (STOCKYARI)**—my personal, mobile-first, autonomous Indian market (NSE/BSE) paper-trading platform.

## 1. CURRENT STATE (DO NOT BREAK)
The codebase already has **19 passing unit & E2E tests** (`test_stockyari_acceptance.py`, `test_autonomy_e2e.py`, `test_v3_upgrade.py`) covering:
- **Immutable Risk Authority (`backend/app/risk/engine.py`, `reservations.py`):** Shared Rs 3,000 Intraday + Options daily risk budget & hard loss lock (warning at Rs 2,400, profits never replenish budget), separate Rs 3,000 Swing per-trade cap (1:2-1:3 R:R), 14:50 IST entry cutoff, unhedged short option block, and stale-data block.
- **Paper-Only Execution (`backend/app/execution/paper_gateway.py`):** Fail-closed `PAPER_ONLY` mode, duplicate `proposal_id` guard, multi-leg option partial-fill recovery (`RECOVERED_FLAT`), and 15:00 IST intraday square-off preserving Swing positions.
- **2026 Indian Cost Engine (`backend/app/portfolio/india_charges.py`):** Effective-dated `2026.04.01` STT, NSE charges, SEBI fees, Stamp Duty, 18% GST, and slippage.
- **5-Agent Autonomous Orchestrator (`backend/app/autonomy/agents.py`, `orchestrator.py`):** Market Research, Strategy Selection, Capital Allocation, Deterministic Risk/Execution, and Portfolio/Learning agents.
- **Strategies & Options (`backend/app/strategies/`):** EMA/RSI/ATR/VWAP indicators, intraday & swing scanners, Black-Scholes Greeks, PCR/Max Pain/OI walls, and defined-risk spread payoff calculator.
- **Security & CI (`backend/app/main.py`, `security.py`, `.github/workflows/ci.yml`, `render.yaml`).**

First, inspect all files in this ZIP. Preserve all working code and ensure all 19 existing tests continue to pass.

---

## 2. NON-NEGOTIABLE RULES
- **Personal App Only:** No user accounts, no login screens, no subscriptions, no payments.
- **PAPER TRADING ONLY:** Never add a live-money order execution route. Python's `DeterministicRiskEngine` always has final authority over the AI.
- **No Fabricated Data or Tests:** Never hardcode fake live prices as `LIVE`, never claim a test passed unless you actually ran it, and never leave fake/unwired buttons in the UI.

---

## 3. YOUR MISSION: COMPLETE THE REMAINING 25% (75% -> 100%)

Implement and test the following 6 remaining deliverables:

### Task 1: Shared PostgreSQL Ledger (SQLAlchemy)
- Upgrade `backend/app/portfolio/ledger_store.py` from raw `sqlite3` to **SQLAlchemy** so `backend/app/main.py` (Render Web Service) and `backend/app/worker.py` (Render Background Worker) share the exact same PostgreSQL database via `DATABASE_URL`.
- Keep SQLite (`:memory:` or local file) working seamlessly when `DATABASE_URL` is not set (for local/CI tests).
- Add idempotent table initialization/migrations and verify full restart recovery of open positions, risk reservations, and autonomy control state.

### Task 2: Official Open-Source Kotak Neo Python SDK (`Kotak-Neo/kotak-neo-python`)
Skip building custom Upstox/Zerodha adapters for now. Wire **MY STOCK YAARI AI (STOCKYARI)** directly to Kotak Neo's official open-source Python SDK: **`Kotak-Neo/kotak-neo-python`** (PyPI package: `kotakneoapi`; do NOT use the archived legacy `kotak-neo-api-v2`).

1. **Dependencies:** Add `kotakneoapi` to `backend/requirements.txt`.
2. **Authentication (`backend/app/data/kotak_neo_provider.py`):**
   - Initialize `NeoAPI(consumer_key=os.getenv("KOTAK_CONSUMER_KEY"), environment="prod")` and authenticate via `client.totp_login(mobile_number=..., ucc=..., totp=...)` (with MPIN/session validation).
   - Provide a secure daily login endpoint (`POST /api/broker/kotak/login` protected by `X-Stockyari-API-Key`) so I can enter my live 6-digit TOTP from my phone each morning at 8:45 AM IST without hardcoding TOTP secrets in `.env`.
3. **Live Market Data & WebSockets:**
   - Use `kotak-neo-python`'s built-in `SFeed` WebSocket client (`neo_api_client.websocket.feed`) and REST quotes/scrip master to stream live NSE equity and NIFTY/BANKNIFTY NFO option-chain prices into `MarketDataRecord` with `DataStatus.LIVE` and exact exchange timestamps.
   - Enable the SDK's built-in rate limiter, retry decorator, and circuit breaker.
   - If the Kotak Neo session is not logged in or credentials are missing, automatically fall back to `DemoMarketDataProvider` (`DataStatus.SAMPLE`), display `DEMO_SAMPLE` in `/api/health`, and block live-signal paper entries until live data is active.
4. **STRICT PAPER-TRADING SAFETY RULE:**
   - Use `kotak-neo-python` **ONLY for live market data, scrip master, and option-chain feeds**.
   - **DO NOT** call `client.place_order()` or route real-money orders to Kotak Neo. All trade executions must continue routing exclusively through our internal `PaperExecutionGateway` (`EXECUTION_MODE = "PAPER_ONLY"`) under the Rs 3,000 combined daily intraday/options risk cap and Rs 3,000 per-trade swing cap.

### Task 3: Wire Live AI Decision Engine & Playbook (`backend/app/ai/research_agent.py`)
- Add live LLM API integration (configurable via `GEMINI_API_KEY` or `ANTHROPIC_API_KEY` using `httpx`) that evaluates ranked setups from the strategy scanners against:
  - `strategies/playbook.md` (create a default Indian market playbook file that I can later append PDFs/rules to)
  - `memory/lessons_learned.json` and `memory/strategy_weights.json`
- Validate every AI response through `parse_and_validate_ai_decision()` and fail safely to `NO_TRADE` on malformed output, timeout, or API error.

### Task 4: Live Telegram Alerts (`backend/app/alerts/telegram.py`)
- Replace the placeholder comment in `send_safe()` with real `httpx.post` calls to the Telegram Bot API with a short timeout (5s) and full exception swallowing so Telegram outages never block risk controls or exits.
- Wire formatted INR alerts for: market open, AI allocation/paper fill, SL/Target hit, Rs 2,400 risk warning, Rs 3,000 daily loss lock, 15:30 daily P&L summary, and 15:45 learning report.

### Task 5: Production Autonomous Background Worker (`backend/app/worker.py`)
- Upgrade `worker.py` from the heartbeat skeleton into a full IST market-hours autonomous loop using `APScheduler` / supervised loop:
  - **09:15-15:30 IST (Mon-Fri, excluding NSE holidays):** Continuously fetch Kotak Neo live quotes & option chain -> run `intraday.py`, `swing.py`, `options.py` scanners -> run `AutonomousOrchestrator.run_cycle()`.
  - **14:50 IST:** Stop new intraday/options entries.
  - **15:00 IST:** Force square-off open intraday/options positions while preserving Swing positions.
  - **15:30 IST:** Send Daily P&L Report via Telegram.
  - **15:45 IST:** Run `SelfLearningEngine` post-market analysis, update `memory/lessons_learned.json`, and send Learning Report.
- Include circuit breakers, retry limits, and `/api/health` worker-heartbeat tracking in the shared database.

### Task 6: Complete 5-Tab Mobile-First PWA (`frontend/`)
- Upgrade `frontend/index.html` (keeping it zero-build or cleanly deployable on Vercel) into a polished Android-first installable PWA with 5 real tabs wired to FastAPI (`X-Stockyari-API-Key`):
  1. **Radar:** Live/Demo market status badge, regime, and latest scanned intraday/swing setups.
  2. **Options:** NIFTY/BANKNIFTY PCR, Max Pain, OI walls, Greeks, and defined-risk spread payoff summary.
  3. **Paper Trades:** Active & closed trades from `/api/trades`, gross/net P&L, Indian charges breakdown, daily Rs 3,000 risk bar, and 1-tap emergency square-off.
  4. **AI Brain:** Win rate, profit factor, `lessons_learned.json`, strategy weights, and audit logs from `/api/logs`.
  5. **Control Center:** Master Autonomy toggle, Intraday/Options/Swing/Learning toggles, Emergency Pause button, **Kotak Neo Morning TOTP Login form** (`POST /api/broker/kotak/login`), API URL/Key config saved in `localStorage`, and system/worker health.

---

## 4. VERIFICATION & FINAL OUTPUT
1. Run the **entire** test suite (`python -m unittest discover -s backend/tests -v` and `pytest`), including:
   - All 19 existing tests
   - New FastAPI `TestClient` route, `X-Stockyari-API-Key` auth, and Kotak TOTP login endpoint tests
   - SQLAlchemy persistence & restart-recovery tests
   - Mocked tests for `kotakneoapi` provider (verifying zero `place_order` calls), Telegram, and LLM
   - End-to-end worker cycle test (09:15 -> 15:45 IST)
2. Update `render.yaml`, `.env.example` (including `KOTAK_CONSUMER_KEY`, `KOTAK_MOBILE_NUMBER`, `KOTAK_UCC`, `KOTAK_MPIN`), `backend/requirements.txt`, and `README.md` with exact mobile-friendly deployment steps for GitHub, Render, and Vercel.
3. Package the completed 100% codebase into **`stockyari-v3-final.zip`** and provide an honest verification report listing every test run and its exact output.
