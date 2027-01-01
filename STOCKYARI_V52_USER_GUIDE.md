# STOCKYARI V5.2 — USER GUIDE (`Trade with Lukas` | `PAPER_ONLY`)

StockYari V5.2 is a strict **PAPER_ONLY** Indian equities & defined-risk options trading assistant engineered for NSE/BSE market structure.

---

## 1. Navigation Tabs

1. **Watch:** Live NIFTY 50, BANK NIFTY, SENSEX, and INDIA VIX tiles with clear `LIVE` / `DELAYED` / `CACHED` / `UNAVAILABLE` badges, NSE/BSE session status, actual exchange update timestamp (never synthetic clock), interactive candlestick & indicator overlays (EMA 9/21, RSI 14, ATR 14, VWAP), Watchlist filter, and AI Quantitative Scanner setups with instant `1-Click Intraday` / `Swing` paper proposals.
2. **Intel:** 10-Agent NSE/BSE Universe Desk (`MultiAgentExplorer` with symbol search, F&O filter, individual 10-agent evaluation, walk-forward backtest trigger), Market Regime synthesis, India VIX analysis, and NSE FII/DII institutional flow history.
3. **Options:** NIFTY & BANKNIFTY option chain with strike/ATM/expiry filters, OI & Volume PCR, Max Pain, Call/Put Walls, Black-Scholes Greeks, and **Leg-Level MTM** vertical spread payoff curve.
4. **Portfolio:** Virtual Demo Account equity/cash/reset controls, Daily Intraday + Options risk gauge (`₹2,400` warning / `₹3,000` lock), 1-Tap Emergency Square-Off (preserves Swing trades), realized/unrealized P&L KPIs, segment metrics, open & closed paper trade tables, and clickable 7-stage Trade Detail Audit Modals.
5. **AI Brain:** Autonomous 10-agent cycle dashboard (`Run All` or per-agent cycle triggers), trade journal form, lessons learned, and system audit logs.
6. **Control:** Strategy kill switches & Emergency Pause toggle, Kotak Neo morning TOTP session login, Upstox backup access token setup, Telegram notification tester (`Trade with Lukas`), Broker & DB persistence diagnostics, and Android Keystore HTTPS API configuration.

---

## 2. Hard Risk Rules Protected Automatically

- **Paper Mode Only:** Real-money orders are blocked at code, configuration, risk, and execution levels.
- **Intraday + Options Daily Risk Cap:** `₹3,000` max daily budget/loss lock (warning at `₹2,400`).
- **Swing Trade Controls:** Max `₹3,000` risk per trade, minimum `2:1` Reward/Risk, preserved across 15:00 IST intraday square-off.
- **Position & Streak Guardrails:** Max `5` concurrent intraday trades, `3` concurrent swing trades, `1` open position per stock, max `2` per sector, auto-lock after `3` consecutive losses.
