# MY STOCK YAARI AI (STOCKYARI) V5 — Deployment, Environment & Android Guide

## 1. Architecture Overview
StockYari V5 runs as three coordinated services (configured in `render.yaml`) plus the Android Capacitor APK:
1. **PostgreSQL (`stockyari-db`)**: Shared persistent ledger, trade journal, instrument master, worker heartbeats, and 10-agent dashboard snapshots.
2. **Backend API (`stockyari-backend`)**: FastAPI + Uvicorn + WebSocket (`/ws/quotes`) serving `/api/*` and the built React/Vite PWA (`frontend/dist`). Runs `alembic upgrade head` on startup.
3. **Autonomous Worker (`stockyari-autonomous-worker`)**: Independent APScheduler worker (`python -m app.worker`) executing market scans, 10-agent evaluations, Kotak Neo TOTP session refresh, EOD 15:00 IST square-off, 15:30/15:45 IST reports, and 18:30 IST FII/DII collection.
4. **Android APK (`StockYari_V4_Debug.apk`)**: Capacitor 6 Android app with hardware-backed Android Keystore (`SecureStoragePlugin`) for `X-Stockyari-API-Key`, configurable HTTPS backend URL, and a 10-point Connection Diagnostics screen.

## 2. Production Environment-Variable Checklist (Render)
Set these in Render Dashboard → Environment / Secret Files (never commit secrets to Git):

| Variable | Required | Service | Purpose |
|---|---|---|---|
| `STOCKYARI_ENV` | Yes | Web + Worker | Set to `production` |
| `EXECUTION_MODE` | Yes | Web + Worker | Must remain `PAPER_ONLY` |
| `STOCKYARI_API_KEY` | Yes | Web | API authentication key (`generateValue: true` in `render.yaml`) |
| `DATABASE_URL` | Yes | Web + Worker | Linked from `stockyari-db` |
| `STOCKYARI_CORS_ORIGINS` | Optional | Web | Defaults to localhost + Capacitor origins; add custom web origin if needed |
| `KOTAK_CONSUMER_KEY` | For Live Data | Web + Worker | Kotak Neo primary market-data API key |
| `KOTAK_MOBILE_NUMBER` | For Live Data | Web + Worker | Registered mobile number |
| `KOTAK_UCC` | For Live Data | Web + Worker | Kotak UCC client code |
| `KOTAK_MPIN` | For Live Data | Web + Worker | Kotak MPIN |
| `KOTAK_TOTP_SECRET` | For Auto-Login | Worker | Base32 TOTP secret for unattended worker session refresh |
| `UPSTOX_ACCESS_TOKEN` | Backup | Web + Worker | Upstox bearer token for automatic failover |
| `TELEGRAM_NOTIFICATIONS_ENABLED` | Optional | Web + Worker | `true` to enable trade/risk alerts |
| `TELEGRAM_BOT_TOKEN` | Optional | Web + Worker | Telegram bot token |
| `TELEGRAM_CHAT_ID` | Optional | Web + Worker | Target Telegram chat ID |
| `GEMINI_API_KEY` / `ANTHROPIC_API_KEY` | Optional | Worker | Optional LLM trade-review enhancement (fail-safe deterministic mode if unset) |

## 3. Render Deployment Steps
1. Push branch `feat/v5-complete-system` (or merge into `main` after review).
2. In Render Dashboard: **New + → Blueprint** → select `rebellokookie-art/stockyari-v4` → Render reads `render.yaml` and creates `stockyari-db`, `stockyari-backend`, and `stockyari-autonomous-worker`.
3. Populate the `sync: false` broker/Telegram secrets in Render Environment Groups.
4. Verify `GET https://<your-app>.onrender.com/api/health` returns `"status": "ok"`, `"paper_only": true`, `"db_healthy": true`.

## 4. Android APK Installation & First-Time Setup
1. Download `StockYari_V4_Debug.apk` from **GitHub Actions → StockYari V4 CI & Android APK → Artifacts** (or Releases on `main`).
2. On your Android phone, open the downloaded APK and allow **Install unknown apps** for your browser/file manager if prompted.
3. Launch **StockYari V4** → tap **Connection Setup** (or **Control** tab).
4. Enter your deployed **HTTPS Backend URL** (e.g., `https://stockyari-backend.onrender.com`) and your `STOCKYARI_API_KEY`.
5. Tap **Test & Reconnect**. The API key is encrypted via Android Keystore (`AES/GCM/NoPadding`) and persisted across restarts.
