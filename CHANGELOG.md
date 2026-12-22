# Changelog

## 5.0.0 (December 2026)

### Agents and scanning
- The ten agents rotate through every listed stock, and through every underlying with live options. No symbol is hard-coded.
- Fixed: one timestamp was used for a whole scan, so every later price counted as stale and all ten agents were blocked.
- Fixed: the central cycle took the whole daily risk budget in its first minute, leaving nothing for the agents.
- The macro agent now receives market breadth, and news covers every stock instead of 13.
- News older than three days and FII/DII figures older than five no longer produce signals; neither had an age limit.

### Risk
- Fixed: the limits on open positions, positions per sector and losses in a row existed but were never applied.
- Fixed: the central cycle and manual trades ignored the virtual capital.
- Fixed: a pause took effect only at the next scan, and the worker could overwrite it.
- Fixed: the Intraday and Swing switches applied only to the central cycle, not to the ten agents.
- Fixed: losses from partial exits did not count until the position was closed, and partial exits freed daily budget.
- Stops and targets are checked every 10 seconds instead of once per scan.

### Market data
- Reads Kotak's official instrument files: symbols, strikes, expiries and tokens were wrong or rejected before.
- Works within the limits measured on the live Kotak API: 40 quotes per call and one candle request per second.
- Fixed: a broker clock slightly ahead of the server made every price unusable.
- Fixed: Upstox prices of closed or untraded stocks were shown as live, and its candles left out the running day.
- Candles that end before today are no longer used for signals during the session.
- Corrected the 2026 holiday list against NSE's circulars. A new year stays blocked until its holidays are set.

### Notifications
- Fixed: every Telegram message wrote the bot token to the worker's log. If others can read that log, replace the token.

### AI review (optional)
- Fixed: the configured Gemini and Anthropic models no longer exist, which blocked every central entry once a key was set.
- Fixed: a failed Gemini request wrote the API key into the activity log. If you used one with V4, replace that key.
- Reviews the best three setups at the same time, and rejects an entry if its price went stale meanwhile.

### API, app and deployment
- The home screen no longer times out: the API serves the worker's scan instead of repeating it.
- Manual trades are filled at the live price, not at the price that was on the screen.
- A stopped worker is reported as `STALLED`. Times are shown in IST.
- Fixed: on a first deployment the API could not start if the worker had created the tables first.
- Fixed: Render's default Python version could not install the packages, and Replit's autoscale would stop the worker.
- A full instrument sync needs 236 MB of memory instead of 872 MB.
- The Android app keeps one signing key from this version on, stores the API key only in the Keystore, and needs Android 6.

### Tests
- The backend suite grew from 139 to more than 230 tests and also runs on PostgreSQL.
- The vendored Kotak SDK runs over HTTP against a local stand-in, and CI drives the APK on an Android emulator.

## Earlier versions

V4.6 (December 2026) was the last V4 release. For V3 see [docs/archive](docs/archive/CHANGELOG_V3.md).
