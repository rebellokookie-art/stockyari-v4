"""Look-Ahead-Bias-Free Backtesting & Walk-Forward Validation Engine for StockYari V5.

Strictly causal bar-by-bar simulation:
- Signals computed ONLY from candles[0..i] (never peeking at bar i+1).
- Entry executed at bar[i+1].open with realistic bid/ask/volatility slippage.
- Stop-loss / Target checked against bar[j] OHLC with gap-through slippage.
- Deducts full Indian statutory charges via calculate_indian_charges.
- Tracks Win Rate, Profit Factor, Expectancy, Max Drawdown, Sharpe, Sortino,
  Avg R-Multiple, Slippage, and Walk-Forward Strategy Stability.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

from app.config import RISK_POLICY
from app.execution.paper_gateway import PaperExecutionGateway
from app.models.schemas import MarketRegime, Side
from app.portfolio.india_charges import calculate_indian_charges
from app.strategies.indicators import adx, atr, bollinger_bands, detect_false_breakout, ema, macd, relative_volume, rsi, support_resistance, supertrend, vwap
from app.strategies.strategy_suite import run_strategy_suite


@dataclass
class BacktestTrade:
    symbol: str
    strategy_name: str
    side: str
    entry_idx: int
    exit_idx: int
    entry_price: float
    exit_price: float
    stop_loss: float
    target_price: float
    quantity: int
    gross_pnl: float
    charges: float
    net_pnl: float
    r_multiple: float
    slippage_bps: float
    exit_reason: str


@dataclass
class BacktestResult:
    symbol: str
    total_bars: int
    total_trades: int
    wins: int
    losses: int
    win_rate_pct: float
    profit_factor: float
    expectancy_inr: float
    total_net_pnl: float
    max_drawdown_inr: float
    max_drawdown_pct: float
    sharpe_ratio: float
    sortino_ratio: float
    avg_r_multiple: float
    avg_slippage_bps: float
    validation_mode: str = "SYNTHETIC_TEST_ONLY"
    dataset_start: str = ""
    dataset_end: str = ""
    limitations: List[str] = field(default_factory=list)
    trades: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class WalkForwardReport:
    symbol: str
    folds: int
    oos_total_trades: int
    oos_win_rate_pct: float
    oos_profit_factor: float
    oos_net_pnl: float
    oos_max_drawdown_inr: float
    oos_sharpe_ratio: float
    strategy_stability: float  # Fraction of OOS folds with positive expectancy (0..1)
    fold_results: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class BacktestEngine:
    def __init__(self, initial_capital: float = RISK_POLICY.DEFAULT_VIRTUAL_CAPITAL):
        self.initial_capital = initial_capital

    @staticmethod
    def _classify_causal_regime(closes: List[float], highs: List[float], lows: List[float]) -> MarketRegime:
        if len(closes) < 25:
            return MarketRegime.SIDEWAYS
        e20 = ema(closes, 20)
        e50 = ema(closes, min(50, len(closes)))
        adx_v = adx(highs, lows, closes)
        ret5 = (closes[-1] - closes[-6]) / closes[-6] * 100.0 if closes[-6] > 0 else 0.0
        if adx_v >= 22 and closes[-1] > e20 > e50 and ret5 > 0.5:
            return MarketRegime.STRONG_BULLISH
        if closes[-1] > e20 and ret5 > 0.1:
            return MarketRegime.WEAK_BULLISH
        if adx_v >= 22 and closes[-1] < e20 < e50 and ret5 < -0.5:
            return MarketRegime.STRONG_BEARISH
        if closes[-1] < e20 and ret5 < -0.1:
            return MarketRegime.WEAK_BEARISH
        return MarketRegime.SIDEWAYS

    @staticmethod
    def load_ohlcv_csv(csv_text: str) -> List[Dict[str, Any]]:
        import csv
        import io
        reader = csv.DictReader(io.StringIO(csv_text.strip()))
        out: List[Dict[str, Any]] = []
        for r in reader:
            ts = str(r.get("ts") or r.get("date") or r.get("Date") or r.get("timestamp") or "").strip()
            o = float(r.get("open") or r.get("Open") or 0)
            h = float(r.get("high") or r.get("High") or 0)
            low_px = float(r.get("low") or r.get("Low") or 0)
            c = float(r.get("close") or r.get("Close") or 0)
            v = int(float(r.get("volume") or r.get("Volume") or 0))
            if min(o, h, low_px, c) > 0:
                out.append({"ts": ts, "open": o, "high": h, "low": low_px, "close": c, "volume": v})
        if out and all(c["ts"] for c in out):
            def timestamp_key(candle: Dict[str, Any]) -> datetime:
                raw_ts = candle["ts"]
                try:
                    parsed = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"Unsupported OHLCV timestamp {raw_ts!r}; use ISO-8601.") from exc
                # Normalize offsets before sorting; naive timestamps are treated as UTC.
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                return parsed.astimezone(timezone.utc)

            out.sort(key=timestamp_key)
        return out

    def run(
        self,
        symbol: str,
        candles: List[Dict[str, Any]],
        warmup_bars: int = 30,
        max_hold_bars: int = 16,
        validation_mode: str = "SYNTHETIC_TEST_ONLY",
        timeframe: str = "15m",
        eval_start_idx: Optional[int] = None,
    ) -> BacktestResult:
        if timeframe:
            filtered = [
                c for c in candles
                if not c.get("interval") or str(c.get("interval")).lower() == str(timeframe).lower()
            ]
            if len(filtered) != len(candles):
                candles = filtered

        start_idx = max(warmup_bars, eval_start_idx if eval_start_idx is not None else warmup_bars)
        if len(candles) <= start_idx + 2:
            result = BacktestResult(symbol, len(candles), 0, 0, 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
            result.validation_mode = validation_mode
            result.dataset_start = str(candles[0].get("ts") or candles[0].get("timestamp") or "") if candles else ""
            result.dataset_end = str(candles[-1].get("ts") or candles[-1].get("timestamp") or "") if candles else ""
            result.limitations.append("Insufficient history: more than warmup_bars + 2 candles are required.")
            return result

        trades: List[BacktestTrade] = []
        i = start_idx
        while i < len(candles) - 2:
            hist = candles[: i + 1]  # Strictly causal: no look-ahead
            closes = [float(c["close"]) for c in hist]
            highs = [float(c["high"]) for c in hist]
            lows = [float(c["low"]) for c in hist]
            vols = [
                int(float(str(c["volume"]))) if c.get("volume") is not None else (1000 if validation_mode == "SYNTHETIC_TEST_ONLY" else 0)
                for c in hist
            ]

            ltp = closes[-1]
            atr_v = max(0.5, atr(highs, lows, closes))
            st = supertrend(highs, lows, closes)
            bb = bollinger_bands(closes)
            sr = support_resistance(highs, lows)
            m = macd(closes)
            features = {
                "ltp": ltp,
                "ema20": ema(closes, 20),
                "ema50": ema(closes, min(50, len(closes))),
                "rsi14": rsi(closes),
                "atr14": atr_v,
                "adx14": adx(highs, lows, closes),
                "vwap": vwap(closes[-20:], vols[-20:]),
                "rvol": relative_volume(vols),
                "macd_hist": m["hist"],
                "supertrend_direction": st["direction"],
                "bb_upper": bb["upper"],
                "bb_lower": bb["lower"],
                "support": sr["support"],
                "resistance": sr["resistance"],
                "false_breakout": detect_false_breakout(highs, lows, closes),
                "spread_bps": 4.0,
            }
            regime = self._classify_causal_regime(closes, highs, lows)
            suite = run_strategy_suite(symbol, features, regime)
            sel = suite.get("selected")
            if not sel:
                i += 1
                continue

            # Enter on NEXT bar open with realistic fill simulation
            next_bar = candles[i + 1]
            entry_open = float(next_bar["open"])
            side = Side(sel["side"])
            raw_vol = next_bar.get("volume")
            if raw_vol is None:
                bar_vol = 50000 if validation_mode == "SYNTHETIC_TEST_ONLY" else 0
            else:
                bar_vol = int(raw_vol)
            sim = PaperExecutionGateway.compute_realistic_fill(
                side=side,
                ref_price=entry_open,
                requested_qty=int(sel["recommended_qty"]),
                bar_volume=bar_vol,
                atr_pct=atr_v / max(1.0, entry_open),
            )
            if sim["status"] == "REJECTED" or sim["filled_qty"] <= 0:
                i += 1
                continue

            fill_px = sim["fill_price"]
            qty = sim["filled_qty"]
            risk_delta = abs(float(sel["entry_price"]) - float(sel["stop_loss"]))
            if risk_delta <= 0:
                i += 1
                continue
            strat_target_delta = abs(float(sel["target_price"]) - float(sel["entry_price"]))
            if strat_target_delta <= 0:
                strat_target_delta = risk_delta * 2.2
            sl = round(fill_px - risk_delta if side == Side.BUY else fill_px + risk_delta, 2)
            tgt = round(fill_px + strat_target_delta if side == Side.BUY else fill_px - strat_target_delta, 2)

            exit_px = float(candles[min(len(candles) - 1, i + max_hold_bars)]["close"])
            exit_idx = min(len(candles) - 1, i + max_hold_bars)
            exit_reason = "TIME_EXIT"

            for j in range(i + 1, min(len(candles), i + 1 + max_hold_bars)):
                b = candles[j]
                b_open, b_high, b_low = float(b["open"]), float(b["high"]), float(b["low"])
                sl_hit = PaperExecutionGateway.simulate_stop_exit(side, sl, b_open, b_low, b_high, atr_v / max(1.0, fill_px))
                if sl_hit is not None:
                    exit_px = sl_hit
                    exit_idx = j
                    exit_reason = "STOP_LOSS"
                    break
                if (side == Side.BUY and b_high >= tgt) or (side == Side.SELL and b_low <= tgt):
                    exit_px = tgt
                    exit_idx = j
                    exit_reason = "TARGET"
                    break

            gross = (exit_px - fill_px) * qty if side == Side.BUY else (fill_px - exit_px) * qty
            buy_v = fill_px * qty if side == Side.BUY else exit_px * qty
            sell_v = exit_px * qty if side == Side.BUY else fill_px * qty
            # Slippage is already baked into compute_realistic_fill() above; deduct statutory charges once.
            charges = calculate_indian_charges(sel["asset_type"], buy_v, sell_v)["total_charges"]
            net = round(gross - charges, 2)
            init_risk = max(1.0, risk_delta * qty)
            trades.append(
                BacktestTrade(
                    symbol=symbol,
                    strategy_name=sel["strategy_name"],
                    side=side.value,
                    entry_idx=i + 1,
                    exit_idx=exit_idx,
                    entry_price=fill_px,
                    exit_price=exit_px,
                    stop_loss=sl,
                    target_price=tgt,
                    quantity=qty,
                    gross_pnl=round(gross, 2),
                    charges=round(charges, 2),
                    net_pnl=net,
                    r_multiple=round(net / init_risk, 2),
                    slippage_bps=sim["slippage_bps"],
                    exit_reason=exit_reason,
                )
            )
            i = exit_idx + 1

        res = self._summarize(symbol, len(candles), trades)
        res.validation_mode = validation_mode
        res.dataset_start = str(candles[0].get("ts") or candles[0].get("timestamp") or "") if candles else ""
        res.dataset_end = str(candles[-1].get("ts") or candles[-1].get("timestamp") or "") if candles else ""
        if validation_mode != "REAL_MARKET_DATA":
            res.limitations.append("Evaluated on non-live/synthetic candles; do NOT extrapolate profitability to live markets.")
        if res.total_trades < 30:
            res.limitations.append(f"Sample size ({res.total_trades} trades) < 30; statistically insufficient.")
        return res

    def _summarize(self, symbol: str, total_bars: int, trades: List[BacktestTrade]) -> BacktestResult:
        if not trades:
            return BacktestResult(symbol, total_bars, 0, 0, 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)

        wins = [t for t in trades if t.net_pnl > 0]
        losses = [t for t in trades if t.net_pnl <= 0]
        gross_wins = sum(t.net_pnl for t in wins)
        gross_losses = abs(sum(t.net_pnl for t in losses))
        pf = round(gross_wins / gross_losses, 2) if gross_losses > 0 else (99.0 if gross_wins > 0 else 0.0)
        total_net = round(sum(t.net_pnl for t in trades), 2)
        expectancy = round(total_net / len(trades), 2)
        win_rate = round(len(wins) / len(trades) * 100.0, 2)

        equity = self.initial_capital
        peak = equity
        max_dd = 0.0
        rets: List[float] = []
        for t in trades:
            rets.append(t.net_pnl / max(1.0, equity))
            equity += t.net_pnl
            peak = max(peak, equity)
            max_dd = max(max_dd, peak - equity)
        max_dd_pct = round(max_dd / max(1.0, peak) * 100.0, 2)

        n_t = len(rets)
        mean_r = sum(rets) / n_t
        denom_dof = max(1, n_t - 1)
        std_r = (sum((r - mean_r) ** 2 for r in rets) / denom_dof) ** 0.5
        downside = [min(0.0, r) for r in rets]
        down_std = (sum(r ** 2 for r in downside) / n_t) ** 0.5 if any(r < 0 for r in downside) else 0.0
        # Annualize by capped trading-year factor rather than sample size N to avoid N-scaling inflation.
        ann_factor = math.sqrt(min(252.0, float(max(1, n_t))))
        sharpe = round((mean_r / std_r) * ann_factor, 2) if std_r > 0 else 0.0
        sortino = round((mean_r / down_std) * ann_factor, 2) if down_std > 0 else (sharpe if mean_r > 0 else 0.0)

        return BacktestResult(
            symbol=symbol,
            total_bars=total_bars,
            total_trades=n_t,
            wins=len(wins),
            losses=len(losses),
            win_rate_pct=win_rate,
            profit_factor=pf,
            expectancy_inr=expectancy,
            total_net_pnl=total_net,
            max_drawdown_inr=round(max_dd, 2),
            max_drawdown_pct=max_dd_pct,
            sharpe_ratio=sharpe,
            sortino_ratio=sortino,
            avg_r_multiple=round(sum(t.r_multiple for t in trades) / n_t, 2),
            avg_slippage_bps=round(sum(t.slippage_bps for t in trades) / n_t, 2),
            trades=[asdict(t) for t in trades],
        )

    def run_walk_forward(
        self,
        symbol: str,
        candles: List[Dict[str, Any]],
        folds: int = 3,
        warmup_bars: int = 30,
        validation_mode: str = "SYNTHETIC_TEST_ONLY",
        timeframe: str = "15m",
    ) -> WalkForwardReport:
        """Evaluates strictly non-overlapping out-of-sample folds sequentially without look-ahead bias."""
        n = len(candles)
        folds = min(max(1, int(folds)), 10)
        if n < (warmup_bars + 20) or folds < 1:
            return WalkForwardReport(symbol, folds, 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)

        usable = n - warmup_bars
        fold_size = max(15, usable // folds)
        fold_results: List[Dict[str, Any]] = []
        oos_trades: List[BacktestTrade] = []

        for f_idx in range(folds):
            oos_start = warmup_bars + f_idx * fold_size
            oos_end = n if f_idx == folds - 1 else min(n, warmup_bars + (f_idx + 1) * fold_size)
            slice_start = max(0, oos_start - warmup_bars)
            eval_rel_start = oos_start - slice_start
            if oos_end - oos_start < 3 or (oos_end - slice_start) <= eval_rel_start + 2:
                break
            res = self.run(
                symbol,
                candles[slice_start:oos_end],
                warmup_bars=warmup_bars,
                validation_mode=validation_mode,
                timeframe=timeframe,
                eval_start_idx=eval_rel_start,
            )
            fold_results.append({
                "fold": f_idx + 1,
                "bars": oos_end - oos_start,
                "trades": res.total_trades,
                "win_rate_pct": res.win_rate_pct,
                "profit_factor": res.profit_factor,
                "net_pnl": res.total_net_pnl,
                "expectancy_inr": res.expectancy_inr,
            })
            for td in res.trades:
                oos_trades.append(BacktestTrade(**td))

        agg = self._summarize(symbol, n, oos_trades)
        pos_folds = sum(1 for fr in fold_results if fr["net_pnl"] > 0)
        stability = round(pos_folds / len(fold_results), 2) if fold_results else 0.0
        return WalkForwardReport(
            symbol=symbol,
            folds=len(fold_results),
            oos_total_trades=agg.total_trades,
            oos_win_rate_pct=agg.win_rate_pct,
            oos_profit_factor=agg.profit_factor,
            oos_net_pnl=agg.total_net_pnl,
            oos_max_drawdown_inr=agg.max_drawdown_inr,
            oos_sharpe_ratio=agg.sharpe_ratio,
            strategy_stability=stability,
            fold_results=fold_results,
        )
