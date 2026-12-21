# MY STOCK YAARI AI (StockYari V5.0.0)

Autonomous Indian Market (NSE/BSE) Paper-Trading & AI Intelligence Platform (`PAPER_ONLY` permanently enforced).

Release version: **5.0.0** across backend, PWA, Android, and CI release metadata. Independent equity agents rotate through the active instrument master in bounded six-symbol pages; the options specialist stays on supported index underlyings.

## Non-Negotiable Safety Rules
- **100% PAPER_ONLY**: Never places real broker orders or calls `place_order()`.
- **Market Data Only**: Kotak Neo (primary) and Upstox (backup) are used strictly for quotes, historical candles, and option chains.
- **Data Labelling & Blocking**: `LIVE`, `DELAYED`, `CACHED`, `DEMO_SAMPLE`, and `UNAVAILABLE` are visibly labeled; `CACHED`, `DEMO_SAMPLE`, `INVALID`, and stale (`>15s`) quotes are blocked from opening paper trades.
- **Deterministic Python Risk Engine**:
  - Combined Intraday + Options daily risk budget: **₹3,000** (warning at **₹2,400**, hard daily loss lock at **₹3,000**).
  - Swing risk cap: **₹3,000** per trade (target range **1:2 to 1:3**, ₹6,000–₹9,000).
  - Intraday/Options entry cutoff: **14:50 IST**; forced square-off: **15:00 IST** (Swing positions preserved).
  - Entry price validated within **2%** of live market quote.

## Replit Deployment (Primary)

1. Import this repository into Replit and use the configured `start_replit.sh` deployment command.
2. Add the following values in **Replit Secrets** (never commit real values to GitHub):
   - `STOCKYARI_ENV=production`
   - `EXECUTION_MODE=PAPER_ONLY`
   - `STOCKYARI_API_KEY` — generate a strong private key.
   - `DATABASE_URL` — PostgreSQL connection string for persistent production data.
   - Kotak Neo data-only credentials: `KOTAK_CONSUMER_KEY`, `KOTAK_MOBILE_NUMBER`, `KOTAK_UCC`, `KOTAK_MPIN`, `KOTAK_TOTP_SECRET`.
   - Optional Upstox backup data token: `UPSTOX_ACCESS_TOKEN`.
   - Optional Telegram notifications: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TELEGRAM_NOTIFICATIONS_ENABLED=true`.
3. Deploy and copy the HTTPS service URL.
4. In the Android app, open **Control → API, Theme & System Health**, enter the HTTPS API URL and the same private API key, then tap **Test Connection**.
5. Confirm the response reports `PAPER_ONLY`, a healthy database, and a running worker before relying on market scans.

The Replit startup script rebuilds the React frontend from source, applies Alembic migrations, starts the autonomous worker, and then starts FastAPI. A blank `DATABASE_URL` falls back to local SQLite and is not the recommended persistent production setup.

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
