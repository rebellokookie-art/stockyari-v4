# StockYari V5.2 — Historical Backtest Report

**Status:** ENGINE SOURCE REVIEWED; NO GENUINE HISTORICAL RUN EXECUTED IN THIS SESSION.

## Existing engine

`backend/app/backtest/engine.py` defines a causal bar-by-bar backtest engine. Its module documentation specifies signals from candles through index i, entry at the next bar open, stop/target checks on later OHLC bars, Indian statutory charges, slippage and performance metrics. Result metadata defaults to `SYNTHETIC_TEST_ONLY`; this must not be presented as historical market performance.

## Results

| Required metric | V5.2 verified value |
|---|---:|
| Total trades | NOT RUN |
| Win rate | NOT RUN |
| Average win / loss | NOT RUN |
| Profit factor | NOT RUN |
| Expectancy | NOT RUN |
| Maximum drawdown | NOT RUN |
| Consecutive losses | NOT RUN |
| Sharpe / Sortino | NOT RUN |
| Performance by regime | NOT RUN |
| Performance by agent | NOT RUN |
| Walk-forward OOS result | NOT RUN |

No real historical dataset, source provenance, symbol/date coverage, corporate-action adjustment or exchange-calendar reconciliation was supplied to this execution environment. Therefore no performance figure is fabricated.

## Required validation protocol

- Obtain verified historical data with provider, instrument ID, exchange, interval, timestamp timezone, retrieval time and data-status provenance.
- Split data chronologically into in-sample, validation and out-of-sample windows.
- Run walk-forward folds; do not optimize on the same bars used for final evaluation.
- Enforce next-bar execution and prohibit look-ahead in indicators, regime classification and universe selection.
- Include brokerage, STT, exchange charges, GST, stamp duty, slippage and bid/ask spread.
- Model gaps through stops, partial fills, lot-size/expiry constraints, holidays, corporate actions and survivorship bias.
- Report per-agent and combined strategy performance with confidence intervals and regime segmentation.
- Mark any synthetic/replay-only results clearly and never mix them with historical-market results.

## Release decision

Historical performance is NOT VERIFIED. The engine's presence and its unit tests are not proof of strategy profitability or robustness.
