# STOCKYARI V5.2 — QUANTITATIVE, RISK, EXECUTION & BACKTESTING REPORT

**Branch:** `feat/v5.2-core-engine-completion`  
**Execution Mode:** `STRICT PAPER_ONLY`

---

## 1. Execution Gateway & Options Lifecycle (`backend/app/execution/paper_gateway.py`, `strategies/options_engine.py`, `autonomy/orchestrator.py`)

1. **Zero Displayed Depth Rejection:** `PaperExecutionGateway.execute_paper_order` now rejects `displayed_qty <= 0` (`status="REJECTED"`, `quantity=0`), while `AutonomousOrchestrator._execute_entry` passes `displayed_qty=None` only when REST quotes lack L2 depth fields (`bid_qty == 0 and ask_qty == 0`).
2. **Eliminated Slippage Double-Counting on Paper Orders:** When `realistic_simulation=True` or `market_quote` is supplied (where slippage is already priced into `fill_price`), `estimated_charges` records statutory `total_charges` rather than adding secondary charge-schedule slippage.
3. **Options Spread Validation & Payoff Bounds:**
   - `validate_option_chain_payload` rejects crossed or non-positive depth (`ce_bid <= 0`, `ce_ask <= 0`, `ce_bid > ce_ask`, or equivalent PE crossed quotes) when bid/ask depth is present.
   - `generate_options_candidates` requires `net_debit < spread_width * 0.90` and bounds `target_price <= spread_width * 0.95` (preventing mathematically impossible targets above vertical spread max width).
   - Added `settle_option_spread_at_expiry(legs, spot_at_expiry)` for intrinsic-value settlement across CE/PE legs.
4. **Leg-Level Options MTM Lifecycle:**
   - `_execute_entry` enables `AssetType.OPTIONS` paper spreads ONLY when validated `LIVE`/`DELAYED` `option_chain` rows and valid leg marks (`evaluate_option_legs_mtm`) are present, continuing to block unverified proposals missing leg-level MTM data.
   - Serialized `option_legs` into `trade_context` so `_monitor_open_positions` tracks open spreads via `evaluate_option_legs_mtm(..., option_chains[symbol])` rather than comparing spread entry price to underlying index spot LTP.

---

## 2. Central Risk Engine (`backend/app/risk/engine.py`, `risk_engine.py`)

- **Immutable Rules Verified:**
  - Combined Intraday + Options daily risk budget: `₹3,000` (warning threshold `₹2,400`).
  - Swing risk budget: `₹3,000` per trade, minimum Reward/Risk `2:1` (`SWING_MIN_RR=2.0`).
  - Concurrent position limits: `5` intraday, `3` swing, max `1` open position per stock, max `2` per sector.
  - `3` consecutive losses trigger persistent session entry lock across restarts.
  - Emergency stop blocks every manual and autonomous entry path.
- **Session Window Calendar Enforcement:** `DeterministicRiskEngine.check_session_window` now consults `app.data.nse_calendar.is_nse_trading_day(now_ist)` to block weekends and NSE holidays while permitting explicit `SPECIAL` trading sessions (e.g., Muhurat trading).

---

## 3. Technical Indicators (`backend/app/strategies/indicators.py`)

1. **Wilder-Smoothed RSI (`rsi`):** Implemented standard Wilder EMA recurrence (`((avg * (period - 1)) + current) / period`) and corrected zero-movement flat closes (`avg_g == 0 and avg_l == 0`) to return `50.0` (instead of `100.0`).
2. **Wilder-Smoothed ADX & ATR (`atr`, `adx`):** Replaced trailing SMA window approximations with Wilder smoothing across TR, +DM, -DM, and DX->ADX series.
3. **Stateful Supertrend (`supertrend`):** Implemented full bar-by-bar Final Upper Band / Final Lower Band ratcheting and trend-flip state progression across the candle series.
4. **Session-Anchored VWAP (`vwap`):** Preserved backward-compatible `(prices, volumes)` calls while adding optional `timestamps` + `now_ist` IST-session date filtering so previous-day high-volume bars do not distort intraday VWAP.

---

## 4. Historical Backtesting (`backend/app/backtest/engine.py`)

1. **Single Slippage Accounting:** Deducted statutory fees (`calculate_indian_charges(...)["total_charges"]`) once per trade because `PaperExecutionGateway.compute_realistic_fill` already applies slippage to `fill_price`.
2. **Strategy Target Preservation:** Preserved `sel["target_price"]` risk-reward distance (`strat_target_delta`) instead of overwriting every strategy target with `2.2 * risk_delta`.
3. **Timeframe Isolation (`timeframe`):** Filtered candles matching `interval == timeframe` when mixed timeframes exist in input data.
4. **Annualized Sharpe / Sortino & Sample Variance:** Fixed sample standard deviation denominator (`max(1, n_t - 1)`) and annualization factor (`math.sqrt(min(252.0, n_t))`) instead of scaling by raw trade count `N`.
5. **Non-Overlapping Out-of-Sample Walk-Forward (`run_walk_forward`):** Added `eval_start_idx` so warmup context precedes each fold without opening or double-counting trades across overlapping fold windows.

### Sample Synthetic Verification Measurement (`SYNTHETIC_TEST_ONLY` — not live profitability)
Run on 240 synthetic 15m bars (`RELIANCE`, `BacktestEngine(initial_capital=100000.0)`):
- Single Run: 4 trades | 4 wins | 0 losses | Win Rate 100.0% | Profit Factor 99.0 | Net P&L ₹21,909.27 | Expectancy ₹5,477.32 | Max Drawdown ₹0.00 | Sharpe 27.97 | Sortino 27.97
- Walk-Forward (3 non-overlapping OOS folds × 70 bars): 3 OOS trades | Win Rate 100.0% | PF 99.0 | OOS Net P&L ₹16,401.90 | Stability 1.0

**Note:** Live multi-year NSE/BSE historical market feeds were not queried in this offline sandbox (`LIVE_AUTHENTICATION_NOT_VERIFIED`); historical metrics above verify engine math on deterministic fixtures only.

---

## 5. Test Results Observed

`pytest -v tests/test_v52_quant_risk_execution.py tests/test_stockyari_acceptance.py tests/test_risk_engine.py tests/test_v5_risk_enforcement.py tests/test_execution_boundaries.py`  
-> **50 passed in 4.49s** (0 failures, 0 skipped).
