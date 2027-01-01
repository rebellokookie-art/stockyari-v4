# StockYari V5.2 — Market Data, Scanner and Broker Report

**Status:** SOURCE REVIEWED; LIVE AUTHENTICATION NOT VERIFIED.  
**Primary:** Kotak Neo. **Fallback:** Upstox.

## Existing source components

- Kotak Neo provider: `backend/app/data/kotak_neo_provider.py` (SDK 3.0.14), REST market data, instrument resolution, quote freshness, historical candles and SFeed bridge.
- Upstox provider: `backend/app/data/upstox_provider.py`, REST v2/v3, WebSocket bridge and token-based authentication.
- Failover manager: `backend/app/data/failover_manager.py`, provider priority, cache and explicit unavailable/demo status.
- Instrument master: `backend/app/data/instrument_master.py`.
- Shared rate limiting: `backend/app/data/rate_limiter.py`.
- NSE calendar: `backend/app/data/nse_calendar.py`.

## Verified source-level controls

- Kotak quote batching is capped at 40 per call in the provider.
- Historical requests are paced at approximately one request per second.
- Quote executability uses a 15-second maximum staleness policy.
- Missing/invalid/future exchange timestamps are not treated as LIVE by Kotak's freshness parser.
- Failover manager's documented priority is Kotak LIVE/DELAYED, Upstox LIVE/DELAYED, real cached quote, then UNAVAILABLE; demo sample is explicit and non-tradable.
- The instrument master is used for dynamic scan universe and option underlyings.
- README describes 60-symbol central scan windows, six-symbol pages per agent, and up to 25 prioritized candle requests.

## Coverage limitation

The current strategy is rate-limit aware but not yet proven to meet a configurable full-universe coverage SLA. The README estimates approximately 40 seconds for a scan and approximately one hour for central coverage of a 5,000-symbol universe; one agent may need roughly 1.5 days. This is not full-market low-latency coverage. A fair comparison must measure symbols evaluated per minute, freshness distribution, skipped symbols, candle backlog, API calls and time-to-next-coverage.

## Broker test status

| Test | Kotak Neo | Upstox |
|---|---|---|
| Authentication with real credentials | NOT VERIFIED | NOT VERIFIED |
| Session validity / refresh | NOT VERIFIED | NOT VERIFIED |
| Instrument-master sync against broker | NOT VERIFIED | NOT VERIFIED |
| REST quote read | NOT VERIFIED | NOT VERIFIED |
| WebSocket connect / heartbeat | NOT VERIFIED | NOT VERIFIED |
| Disconnect / reconnect | NOT VERIFIED | NOT VERIFIED |
| Historical OHLCV | NOT VERIFIED | NOT VERIFIED |
| Index feed | Source exists; runtime NOT VERIFIED | Source exists; runtime NOT VERIFIED |
| Option chain / expiry / strike mapping | NOT VERIFIED | NOT VERIFIED |
| Timestamp freshness and delayed classification | Source controls present; live behavior NOT VERIFIED | Source controls present; live behavior NOT VERIFIED |
| Primary-to-fallback and recovery | Tests exist; authenticated live behavior NOT VERIFIED | Tests exist; authenticated live behavior NOT VERIFIED |

No authenticated request was made. Do not label broker connectivity LIVE or HEALTHY from code presence or mock tests. When credentials are absent, expected diagnostic is `LIVE_AUTHENTICATION_NOT_VERIFIED`.

## Required next measurements

For every scan cycle persist: start/end, symbols requested/evaluated/skipped, exchange/segment, instrument-master version, quote source and status, oldest/newest exchange timestamps, candle cache hit/miss, broker calls and throttles, agent execution states, signals, errors, retries, total duration and next-page cursor. Use a bounded queue and a shared provider limiter; never parallelize around rate limits.
