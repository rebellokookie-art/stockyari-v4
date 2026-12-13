# MY STOCK YAARI AI (StockYari V4.1)

Autonomous Indian Market (NSE/BSE) Paper-Trading & AI Intelligence Platform (`PAPER_ONLY` permanently enforced).

## Non-Negotiable Safety Rules
- **100% PAPER_ONLY**: Never places real broker orders or calls `place_order()`.
- **Market Data Only**: Kotak Neo (primary) and Upstox (backup) are used strictly for quotes, historical candles, and option chains.
- **Data Labelling & Blocking**: `LIVE`, `DELAYED`, `CACHED`, `DEMO_SAMPLE`, and `UNAVAILABLE` are visibly labeled; `CACHED`, `DEMO_SAMPLE`, `INVALID`, and stale (`>15s`) quotes are blocked from opening paper trades.
- **Deterministic Python Risk Engine**:
  - Combined Intraday + Options daily risk budget: **₹3,000** (warning at **₹2,400**, hard daily loss lock at **₹3,000**).
  - Swing risk cap: **₹3,000** per trade (target range **1:2 to 1:3**, ₹6,000–₹9,000).
  - Intraday/Options entry cutoff: **14:50 IST**; forced square-off: **15:00 IST** (Swing positions preserved).
  - Entry price validated within **2%** of live market quote.

## Dynamic NSE & BSE Instrument Universe (No Hardcoded Stock Limit)
- **Primary Source**: Kotak Neo `scrip_master` (`nse_cm`, `bse_cm`, `nse_fo`, `bse_fo`).
- **Backup Source**: Upstox public/authenticated instrument master (`NSE.json.gz`, `BSE.json.gz`).
- **Incremental Sync & Discovery**: Runs automatically on worker startup if empty and daily at **08:30 IST**, or manually via `POST /api/instruments/sync`. Tracks newly listed securities (`is_newly_listed`) and delisted/inactive instruments (`is_active=false`).
- **Universal Search & Dynamic F&O**: `GET /api/instruments/search?q=...`, `GET /api/instruments/stats`, and `GET /api/instruments/fno/{underlying}` dynamically resolve equities, ETFs, indices, expiries, strikes, and lot sizes without assuming every stock has F&O.
- **Full-Market Scanner**: `GET /api/scanner/run` supports `exchange`, `instrument_type`, `sector`, `min_price`, `max_price`, `min_volume`, `min_rvol`, `market_cap_tier`, `signal_type`, `has_fno_only`, and pagination with two-stage batching and liquidity prioritisation.

## Database Setup
- **Local SQLite (default)**: Leave `DATABASE_URL` unset; `SQLITE_PATH=stockyari_v4_ledger.db` is created automatically on startup.
- **Production PostgreSQL**:
  1. Provision a PostgreSQL database and set `DATABASE_URL=postgresql://user:password@host:5432/stockyari_v4`.
  2. Run Alembic migrations from `backend/`:
     ```bash
     cd backend
     PYTHONPATH=. alembic upgrade head
     ```

## Telegram Bot Setup (Paper Trade Notifications)
1. Open **@BotFather** on Telegram and send `/newbot`. Follow the prompts to name your bot and copy the **Bot Token**.
2. Start a chat with your new bot (send `/start`), then find your **Chat ID** via **@userinfobot** or by visiting `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates`.
3. Set environment variables on your backend & worker:
   ```env
   TELEGRAM_BOT_TOKEN=your-bot-token
   TELEGRAM_CHAT_ID=your-chat-id
   TELEGRAM_NOTIFICATIONS_ENABLED=true
   ```
4. Verify in the app under **Settings -> Telegram Trade Notifications -> Send Test Telegram Alert** (or `POST /api/alerts/telegram/test`).

## Local Development & Verification
```bash
# Backend tests
cd backend
pip install -r requirements.txt
PYTHONPATH=. python3 -m unittest discover -s tests -v
PYTHONPATH=. pytest -v

# Start Backend API & Worker
uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000
PYTHONPATH=backend python3 -m app.worker

# Frontend TypeScript check & production build
cd frontend
npm ci
npx tsc --noEmit
npm run build
npx cap sync android
```

## Android APK Build
Build via GitHub Actions (`.github/workflows/ci-and-apk.yml`) or locally with Android SDK (`ANDROID_HOME`) configured:
```bash
cd frontend/android
./gradlew assembleDebug --no-daemon
```
