# MY STOCK YAARI AI — StockYari V4 (PAPER_ONLY)

Personal, Android-first Indian market (NSE/F&O) quantitative analysis and autonomous paper-trading platform.

## Architecture
- **Frontend:** React + TypeScript + Vite Android-installable PWA (`frontend/`) with 5 tabs: **Radar**, **Options**, **Trades**, **AI Brain**, **Control**.
- **Backend:** Python + FastAPI (`backend/app/main.py`) with `X-Stockyari-API-Key` security, serving both REST APIs and the built PWA.
- **Deterministic Risk Authority (`backend/app/risk/engine.py` & `backend/app/risk/risk_engine.py`):**
  - `PAPER_ONLY = True` (no real broker order placement route exists).
  - Intraday + Options shared ₹3,000 daily risk budget, warning at ₹2,400, hard realized-loss lock at ₹3,000, profits never replenish the daily budget.
  - 14:50 IST entry cutoff; 15:00 IST automatic square-off (Swing preserved).
  - Swing separate bucket: max ₹3,000 risk/trade, 1:2–1:3 R:R (₹6,000–₹9,000 target).
- **Market Data & Failover (`backend/app/data/`):** Kotak Neo (`kotakneoapi`) primary -> Upstox v2 secondary -> explicit `DEMO_SAMPLE` / `UNAVAILABLE` (paper execution blocked on non-live/stale data).
- **Persistence:** SQLAlchemy + Alembic (`backend/alembic/`) supporting PostgreSQL (`DATABASE_URL`) and SQLite.
- **Background Worker:** APScheduler (`backend/app/worker.py`) in `Asia/Kolkata` timezone.

## Replit Deployment Steps
1. Create a new Replit project and upload/import this codebase (or push to GitHub and import).
2. In Replit **Secrets**, add `STOCKYARI_API_KEY`, `DATABASE_URL` (Replit PostgreSQL), `KOTAK_CONSUMER_KEY`, `KOTAK_MOBILE_NUMBER`, `KOTAK_UCC`, `KOTAK_MPIN`, and optionally `UPSTOX_ACCESS_TOKEN`, `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.
3. Click **Run** — `.replit` executes `start_replit.sh`, which runs Alembic migrations, starts the APScheduler worker, and serves FastAPI + the built React PWA on port `8000`.
4. Use Replit **Deploy -> Autoscale / Reserved VM** to get your permanent HTTPS URL.

## Android PWA Installation
1. Open your deployed Replit HTTPS URL in **Chrome on Android**.
2. Tap the **⋮** menu -> **Install app** (or **Add to Home screen**).
3. Open **Control** tab -> enter your `X-Stockyari-API-Key` -> **Save API Config**.
4. Each morning at ~8:45 AM IST, enter your 6-digit **Kotak Neo TOTP** in the **Control** tab to activate `LIVE` market data.

## Running Tests Locally
```bash
cd backend
python3 -m pytest -v
```
