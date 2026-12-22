# StockYari V5: deployment, environment and Android guide

## 1. What runs

| Part | Command | Job |
|---|---|---|
| Database | PostgreSQL | Trades, virtual account, instrument list, settings, worker status |
| API (`stockyari-backend`) | `uvicorn app.main:app` after `alembic upgrade head` | Serves `/api/*`, `/ws/quotes` and the web version of the app |
| Worker (`stockyari-autonomous-worker`) | `python -m app.worker` | Scans, trades on paper, checks stops, squares off at 15:00 IST, sends reports |
| Android app | `StockYari_V5_Debug.apk` | Talks to the API over HTTPS |

The API and worker may start in either order. Both must use the same `DATABASE_URL`.
The worker has to run all the time: a host that sleeps when nobody visits will not trade.

## 2. Environment variables

| Variable | Needed | Service | Purpose |
|---|---|---|---|
| `STOCKYARI_ENV` | Yes | Both | `production` |
| `STOCKYARI_API_KEY` | Yes | API | The key the app sends. Without it, production rejects every request. |
| `DATABASE_URL` | Yes | Both | PostgreSQL connection string |
| `KOTAK_CONSUMER_KEY` | For live prices | Both | Enough for quotes, candles, option chains and instrument lists |
| `KOTAK_MOBILE_NUMBER`, `KOTAK_UCC`, `KOTAK_MPIN`, `KOTAK_TOTP_SECRET` | Optional | Worker | Logs in at start, 09:00 and 13:00 IST. If the login fails, prices still arrive through the consumer key. |
| `UPSTOX_ACCESS_TOKEN` | Optional | Both | Backup prices and instrument list |
| `NSE_HOLIDAYS_JSON` | From 1 January 2027 | Both | Holidays of a new year, see README. Until then trading is blocked. |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Optional | Both | Trade and risk messages |
| `GEMINI_API_KEY` or `ANTHROPIC_API_KEY` | Optional | Worker | Extra review of each setup. It can only veto trades, never add them. If it fails, that scan opens nothing. |
| `GEMINI_MODEL`, `ANTHROPIC_MODEL` | Optional | Worker | Another model, for example when a provider retires the default |
| `STOCKYARI_CORS_ORIGINS` | Optional | API | Only if you host the web app on another domain |

`EXECUTION_MODE` appears in the templates for clarity. The code ignores it and always uses `PAPER_ONLY`.

## 3. Deploy on Render

1. Merge into `main`.
2. **New + → Blueprint**, choose this repository. Render reads `render.yaml` and creates the database, API and worker.
3. Fill in the secrets that Render asks for, on both services.
4. Open `https://<your-api>.onrender.com/api/health`. Expect `"paper_only": true`, `"db_healthy": true`, and after a
   few minutes a `worker_heartbeat` with status `RUNNING`.

`.python-version` pins Python 3.11, because the pinned packages have no builds for Render's current default, 3.14.
With a full instrument list (181,000 entries) the worker peaked at 282 MB of memory and the API at 140 MB.

## 4. Deploy on Replit

Use a **Reserved VM** (`deploymentTarget = "vm"`, already set). Autoscale stops the app when nobody visits, which also
stops the worker. Add the variables above as Secrets, including a `DATABASE_URL`: without one, trades are kept in a file
that a new deployment can discard.

## 5. Install the Android app

**Coming from V4: uninstall StockYari V4 first.** V4 test builds were signed with keys that no longer exist, so Android
refuses to update them. Uninstalling removes only the saved server address and key; trades are stored on the server.
From V5 on, every build has the same signature and installs over the previous one.

1. Download `StockYari_V5_Debug.apk`:
   - after merging: **Releases → StockYari V5 Debug APK (Latest)**
   - before merging: **Actions → the latest run of the pull request → Artifacts → StockYari_V5_Debug** (a ZIP file; unpack it)
2. Open the file on the phone and allow installing from that source. Android 6 or newer is required.
3. In the app: **Control → Connection Diagnostics & API Configuration**. Enter the HTTPS address and your `STOCKYARI_API_KEY`,
   then tap **Test & Reconnect**. Expect "Backend connected · 5.0.0 · PAPER_ONLY".

The key is encrypted with the phone's Keystore. This is a debug build for personal use. A Play Store release would need its own private signing key.

## 6. Upgrade a V4 server

Deploy as usual. Migrations run at start and keep all trades and settings. On the first instrument sync, old entries such
as `RELIANCE-EQ` are replaced by `RELIANCE`; a position that was opened under the old name is still priced and closed.

Trades will be smaller than in V4. V4 sized them by risk alone and could hold ₹8 lakh of stock on a ₹1 lakh account.
V5 keeps each trade within its wallet. To trade larger, raise the capital under **Portfolio → Set Capital**.

## 7. When something looks wrong

| You see | Meaning |
|---|---|
| Worker `STALLED` | No sign of life for five minutes. Check the worker's logs and restart it. |
| `Instrument master invalid` | No instrument list yet. The worker retries every five minutes; check `KOTAK_CONSUMER_KEY`. |
| `Unverified NSE holiday calendar` | Set `NSE_HOLIDAYS_JSON` (section 2). |
| `Consecutive-loss protection` | Three losses in a row today. Entries resume after a win or on the next trading day. |
| `Insufficient virtual capital` | The agent's wallet is already invested, or one share costs more than it holds. |
| Prices show `—` outside market hours | Normal. Prices older than 15 seconds are not shown as live. |
