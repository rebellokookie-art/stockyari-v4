# StockYari V5 — Indian Market Trading Playbook (PAPER_ONLY)

## 1. Non-Negotiable Risk Rules
- **Execution Mode:** `PAPER_ONLY`, permanently. There is no live order route.
- **Intraday + Options Shared Daily Budget:** ₹3,000 max risk per day.
  - Warning threshold: ₹2,400.
  - Hard daily loss lock: ₹3,000 realized loss.
  - Profits NEVER replenish the daily risk budget.
  - Entry cutoff: **14:50 IST**.
  - Mandatory square-off: **15:00 IST**.
- **Swing Equity Separate Bucket:**
  - Maximum ₹3,000 risk per trade.
  - Minimum Risk:Reward 1:2 to 1:3 (suggested profit target ₹6,000–₹9,000).
  - Never force-closed at 15:00 IST intraday square-off.

## 2. Intraday Setups (09:20–14:45 IST)
- **VWAP + RVOL Momentum:** Price > VWAP, RVOL > 1.8x, EMA(9) > EMA(21), RSI(14) between 55 and 72.
- **Opening Range Breakout (ORB):** 15-min high/low breakout with volume expansion > 1.5x average.

## 3. Options Intelligence (NIFTY / BANKNIFTY)
- **Defined-Risk Spreads Only:** Bull Call Spread, Bear Put Spread, Iron Condor.
- **No Naked Short Options:** Every short CE/PE leg must be hedged by a protective long leg of equal or greater quantity.
- **Context Filters:** Check PCR (OI), Max Pain magnet, Call/Put OI walls, and India VIX.

## 4. Swing Setups (Multi-Day)
- **VCP / EMA(21) Pullback:** Strong uptrend (Close > EMA50 > EMA200), tight consolidation, volume dry-up followed by breakout.
- **Trailing Stop-Loss:** Trail SL to breakeven at +1R, then trail below 20 EMA / swing low.
