> **Archived.** Describes V3.0 and no longer matches the code. See [README](../../README.md) and [CHANGELOG](../../CHANGELOG.md) for V5.

# MY STOCK YAARI AI — V3.0 Upgrade Log

## Upgraded from V2.0 -> V3.0
1. **Strategies:** Added `indicators.py` (EMA, RSI, ATR, VWAP), `intraday.py` (12 intraday strategies + spread/liquidity filter), `swing.py` (9 swing strategies + RS/delivery filters), and `options_payoff.py` (defined-risk spread max loss, max profit, breakeven calculator).
2. **Risk Reservations:** Added `risk/reservations.py` enforcing that profits never replenish the ₹3,000 daily intraday/options risk budget and reservations release only on confirmed closure.
3. **Authorized Broker Adapters:** Added `data/providers.py` with Kotak Neo, Upstox, Zerodha Kite Connect adapters plus clearly labelled `DEMO_MODE_SIMULATOR` (`DataStatus.SAMPLE`).
4. **API Security & Audit Logs:** Added `X-Stockyari-API-Key` authentication and `/api/logs` + `/api/trades` endpoints to `backend/app/main.py`.
5. **Functional Mobile PWA:** Added `frontend/index.html` wired directly to FastAPI endpoints.
6. **CI Pipeline:** Added `.github/workflows/ci.yml`.
