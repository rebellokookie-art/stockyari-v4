# MY STOCK YAARI AI (StockYari V5.0.0)

Autonomous **paper trading** for Indian equities (NSE and BSE): an Android app, an API and an always-on worker.
A central strategy cycle and ten independent agents scan the live market, trade with virtual money, and explain every decision.

**No real money is ever used.** The app has no order route. Kotak Neo and Upstox supply prices, candles, option chains
and instrument lists, nothing else. `PAPER_ONLY` is fixed in code and cannot be changed by configuration.

- Deploying, connecting the app, upgrading from V4: [V5_DEPLOYMENT_AND_ENV_GUIDE.md](V5_DEPLOYMENT_AND_ENV_GUIDE.md)
- What changed: [CHANGELOG.md](CHANGELOG.md)

## Limits enforced on every trade

They are checked in one place, for the central cycle, the ten agents and manual trades alike, and survive a restart.

| Limit | Value |
|---|---|
| Intraday and options risk per day | ₹3,000 in total, warning at ₹2,400. Used risk is not returned when a trade closes. |
| Loss lock | No new intraday entries for the day once losses reach ₹3,000 |
| Swing risk | ₹3,000 per trade and in total, reward at least twice the risk |
| Open positions | 5 intraday, 3 swing, 1 per stock, 2 per sector¹ |
| Losing streak | 3 losses in a row stop entries until a win or the next trading day |
| Capital | A trade must fit its agent's own wallet (₹10,000 each of ₹1,00,000). Manual trades may use the account's free cash. |
| Hours | Entries 09:15–14:50 IST, intraday square-off at 15:00, nothing on NSE holidays |
| Data | A price older than 15 seconds, cached, invalid or simulated never opens or closes a trade |

**Emergency Pause** stops autonomous entries, even in the middle of a scan; open positions are still managed.
**Emergency stop** (`POST /api/risk/emergency-stop`) also blocks manual entries.

¹ For about 90 large companies. Broker files carry no sector data, so other stocks are not covered.

## How the market is scanned

1. The worker downloads Kotak's instrument files each trading day at 08:45 IST and retries every five minutes until all
   four have arrived. Upstox is the backup source. Without an instrument list nothing is scanned or traded.
2. The central cycle takes 60 symbols per scan, F&O stocks first, then the rest of NSE, then companies listed only on BSE.
   It requests candles for the 25 biggest movers among them.
3. Each agent takes its own page of six symbols per scan and continues where it left off. The options agent rotates
   through every underlying that has live option contracts. No symbol is hard-coded.
4. Stops and targets are checked every 10 seconds, independently of the scan.

Kotak serves only about one candle request per second, which the API and worker share. A scan therefore takes roughly
40 seconds. With 5,000 listed companies the central cycle comes round in about an hour, and one agent in about a day and a half.

## Every December: set next year's holidays

The app knows official NSE & BSE holidays up to the end of **2027** (including NSE circular `NSE/CMTR/78111` & BSE Notice `20261222-8`)
and **blocks all trading in a year it does not know** (2028+). When NSE publishes the list for 2028, set `NSE_HOLIDAYS_JSON` on both services,
for example `{"2028-01-26": "Republic Day"}` with every weekday holiday in it, or add the dates to `backend/app/data/nse_calendar.py`.
For special sessions such as Diwali Muhurat Trading (29 October 2027), set `NSE_SPECIAL_SESSIONS_JSON` once the exchanges notify the session window.

## Not included

- **Options trades.** Options are analysed, but opening them is blocked until each leg can be priced and closed safely.
- **Swing trades from the central cycle.** They need delivery volumes, which neither broker supplies.
  The institutional agent does open swing trades.

## Development

```bash
# Backend (Python 3.11)
cd backend
pip install -r requirements.txt
PYTHONPATH=. python -m unittest discover -s tests -v
PYTHONPATH=. pytest -v                        # add TEST_POSTGRES_URL=... to include the PostgreSQL tests

# API and worker, from the repository root
uvicorn app.main:app --app-dir backend --port 8000
PYTHONPATH=backend python -m app.worker

# The API with a simulated broker, always at Tuesday 10:30, to try the app at any hour
cd backend && pip install time-machine && PYTHONPATH=. python -m tests.e2e_server --api-key any-key

# Frontend (Node 22)
cd frontend
npm ci && npm test && npx tsc --noEmit && npm run build

# Android (Java 17 and the Android SDK)
npx cap sync android
cd android && ./gradlew testDebugUnitTest assembleDebug
```

`.github/workflows/ci-and-apk.yml` runs all of this on every pull request, then installs the finished APK on an
Android 14 emulator and drives it against that simulated backend. On `main` it also publishes the APK as a release.
