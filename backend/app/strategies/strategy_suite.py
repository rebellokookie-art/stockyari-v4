"""11-Module Regime-Aware Strategy Engine for StockYari V4.3-V4.6.

Covers all required strategy families:
1. Trend Following
2. Breakouts
3. Breakdowns
4. Pullbacks
5. Reversals
6. Momentum
7. Mean Reversion
8. Intraday
9. Scalping
10. Swing Trading
11. Defined-Risk Options

Every strategy defines: entry, exit, stop_loss, target_1, target_2, position_sizing,
timeframe, suitable_regimes, min_rvol/liquidity, max_risk, invalidation_conditions,
and returns explicit WAIT / NO_TRADE when no valid setup exists.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

from app.config import RISK_POLICY
from app.models.schemas import AssetType, MarketRegime, Side


@dataclass
class StrategyEvaluation:
    strategy_name: str
    family: str
    decision: str  # ENTER, WAIT, NO_TRADE
    symbol: str
    asset_type: AssetType
    side: Optional[Side] = None
    timeframe: str = "15m"
    entry_price: float = 0.0
    stop_loss: float = 0.0
    target_price: float = 0.0
    target_2: float = 0.0
    recommended_qty: int = 0
    max_risk_inr: float = 0.0
    suitable_regimes: List[str] = field(default_factory=list)
    liquidity_requirement: str = "RVOL >= 1.0"
    exit_rules: str = ""
    invalidation_conditions: List[str] = field(default_factory=list)
    quality_score: float = 0.0
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["asset_type"] = self.asset_type.value
        d["side"] = self.side.value if self.side else None
        return d


class BaseStrategyModule:
    strategy_name: str = "BaseStrategy"
    family: str = "BASE"
    asset_type: AssetType = AssetType.EQUITY_INTRADAY
    timeframe: str = "15m"
    suitable_regimes: List[MarketRegime] = []
    min_rvol: float = 1.0
    max_risk_inr: float = 1500.0
    exit_rules: str = "Exit at target, stop-loss, or 15:00 IST intraday square-off."

    def _wait(self, symbol: str, reason: str, invalidations: Optional[List[str]] = None) -> StrategyEvaluation:
        return StrategyEvaluation(
            strategy_name=self.strategy_name,
            family=self.family,
            decision="NO_TRADE" if "Regime" in reason or "Liquidity" in reason else "WAIT",
            symbol=symbol,
            asset_type=self.asset_type,
            timeframe=self.timeframe,
            suitable_regimes=[r.value for r in self.suitable_regimes],
            liquidity_requirement=f"RVOL >= {self.min_rvol}",
            max_risk_inr=self.max_risk_inr,
            exit_rules=self.exit_rules,
            invalidation_conditions=invalidations or [reason],
            reason=reason,
        )

    def _size_qty(self, entry: float, sl: float, budget: float) -> int:
        rps = abs(entry - sl)
        if rps <= 0:
            return 0
        return max(0, math.floor(min(budget, self.max_risk_inr) / rps))

    def evaluate(self, symbol: str, features: Dict[str, Any], regime: MarketRegime) -> StrategyEvaluation:
        if features.get("data_status", "LIVE") not in ("LIVE", "DELAYED"):
            return self._wait(symbol, "Reliable market data unavailable.")
        if features.get("timeframe", self.timeframe) != self.timeframe:
            return self._wait(symbol, f"Requires {self.timeframe} candles.")
        if self.suitable_regimes and regime not in self.suitable_regimes:
            return self._wait(symbol, f"Regime {regime.value} unsuitable for {self.strategy_name}.")
        rvol = float(features.get("rvol") or 0.0)
        if rvol < self.min_rvol:
            return self._wait(symbol, f"Liquidity/RVOL {rvol:.2f} below minimum {self.min_rvol}.")
        return self._evaluate_setup(symbol, features, regime)

    def _evaluate_setup(self, symbol: str, features: Dict[str, Any], regime: MarketRegime) -> StrategyEvaluation:
        raise NotImplementedError


class TrendFollowingStrategy(BaseStrategyModule):
    strategy_name = "EMA_SUPERTREND_TREND"
    family = "TREND_FOLLOWING"
    timeframe = "15m"
    suitable_regimes = [MarketRegime.STRONG_BULLISH, MarketRegime.WEAK_BULLISH, MarketRegime.STRONG_BEARISH, MarketRegime.WEAK_BEARISH]
    min_rvol = 1.1
    max_risk_inr = 1500.0

    def _evaluate_setup(self, symbol: str, f: Dict[str, Any], regime: MarketRegime) -> StrategyEvaluation:
        ltp, ema20, ema50, atr_v = float(f["ltp"]), float(f["ema20"]), float(f["ema50"]), max(0.5, float(f.get("atr14") or f["ltp"] * 0.008))
        adx_v = float(f.get("adx14") or 0.0)
        if adx_v < 20.0:
            return self._wait(symbol, f"ADX {adx_v:.1f} < 20: trend too weak.")
        if ltp > ema20 > ema50 and regime in (MarketRegime.STRONG_BULLISH, MarketRegime.WEAK_BULLISH):
            sl = round(ltp - 1.5 * atr_v, 2)
            t1 = round(ltp + 3.0 * atr_v, 2)
            t2 = round(ltp + 4.5 * atr_v, 2)
            return StrategyEvaluation(self.strategy_name, self.family, "ENTER", symbol, self.asset_type, Side.BUY, self.timeframe, ltp, sl, t1, t2, self._size_qty(ltp, sl, self.max_risk_inr), self.max_risk_inr, [r.value for r in self.suitable_regimes], f"RVOL >= {self.min_rvol}", self.exit_rules, ["Close below EMA20", "ADX drops below 18"], 82.0, "EMA20>EMA50 bullish trend with ADX confirmation.")
        if ltp < ema20 < ema50 and regime in (MarketRegime.STRONG_BEARISH, MarketRegime.WEAK_BEARISH):
            sl = round(ltp + 1.5 * atr_v, 2)
            t1 = round(ltp - 3.0 * atr_v, 2)
            t2 = round(ltp - 4.5 * atr_v, 2)
            return StrategyEvaluation(self.strategy_name, self.family, "ENTER", symbol, self.asset_type, Side.SELL, self.timeframe, ltp, sl, t1, t2, self._size_qty(ltp, sl, self.max_risk_inr), self.max_risk_inr, [r.value for r in self.suitable_regimes], f"RVOL >= {self.min_rvol}", self.exit_rules, ["Close above EMA20"], 82.0, "EMA20<EMA50 bearish trend with ADX confirmation.")
        return self._wait(symbol, "EMA alignment not aligned with market regime.")


class BreakoutStrategy(BaseStrategyModule):
    strategy_name = "RANGE_RESISTANCE_BREAKOUT"
    family = "BREAKOUT"
    timeframe = "15m"
    suitable_regimes = [MarketRegime.STRONG_BULLISH, MarketRegime.WEAK_BULLISH, MarketRegime.LOW_VOLATILITY]
    min_rvol = 1.4
    max_risk_inr = 1500.0

    def _evaluate_setup(self, symbol: str, f: Dict[str, Any], regime: MarketRegime) -> StrategyEvaluation:
        ltp = float(f["ltp"])
        res = float(f.get("resistance") or 0.0)
        atr_v = max(0.5, float(f.get("atr14") or ltp * 0.008))
        if f.get("false_breakout"):
            return self._wait(symbol, "False breakout detected — avoiding bull trap.")
        if res > 0 and ltp > res:
            sl = round(res - 0.8 * atr_v, 2)
            t1 = round(ltp + 2.2 * abs(ltp - sl), 2)
            t2 = round(ltp + 3.2 * abs(ltp - sl), 2)
            return StrategyEvaluation(self.strategy_name, self.family, "ENTER", symbol, self.asset_type, Side.BUY, self.timeframe, ltp, sl, t1, t2, self._size_qty(ltp, sl, self.max_risk_inr), self.max_risk_inr, [r.value for r in self.suitable_regimes], f"RVOL >= {self.min_rvol}", self.exit_rules, [f"Re-entry below resistance ₹{res:.2f}"], 84.0, f"High-RVOL breakout above ₹{res:.2f}.")
        return self._wait(symbol, "Price below resistance; awaiting breakout.")


class BreakdownStrategy(BaseStrategyModule):
    strategy_name = "SUPPORT_BREAKDOWN"
    family = "BREAKDOWN"
    timeframe = "15m"
    suitable_regimes = [MarketRegime.STRONG_BEARISH, MarketRegime.WEAK_BEARISH]
    min_rvol = 1.4
    max_risk_inr = 1500.0

    def _evaluate_setup(self, symbol: str, f: Dict[str, Any], regime: MarketRegime) -> StrategyEvaluation:
        ltp = float(f["ltp"])
        sup = float(f.get("support") or 0.0)
        atr_v = max(0.5, float(f.get("atr14") or ltp * 0.008))
        if f.get("false_breakout"):
            return self._wait(symbol, "False breakdown detected — avoiding bear trap.")
        if sup > 0 and ltp < sup:
            sl = round(sup + 0.8 * atr_v, 2)
            t1 = round(ltp - 2.2 * abs(sl - ltp), 2)
            t2 = round(ltp - 3.2 * abs(sl - ltp), 2)
            return StrategyEvaluation(self.strategy_name, self.family, "ENTER", symbol, self.asset_type, Side.SELL, self.timeframe, ltp, sl, t1, t2, self._size_qty(ltp, sl, self.max_risk_inr), self.max_risk_inr, [r.value for r in self.suitable_regimes], f"RVOL >= {self.min_rvol}", self.exit_rules, [f"Reclaim above support ₹{sup:.2f}"], 81.0, f"High-RVOL breakdown below ₹{sup:.2f}.")
        return self._wait(symbol, "Price holding above support.")


class PullbackStrategy(BaseStrategyModule):
    strategy_name = "EMA20_PULLBACK"
    family = "PULLBACK"
    timeframe = "15m"
    suitable_regimes = [MarketRegime.STRONG_BULLISH, MarketRegime.WEAK_BULLISH]
    min_rvol = 1.0
    max_risk_inr = 1200.0

    def _evaluate_setup(self, symbol: str, f: Dict[str, Any], regime: MarketRegime) -> StrategyEvaluation:
        ltp, ema20, ema50 = float(f["ltp"]), float(f["ema20"]), float(f["ema50"])
        rsi14 = float(f.get("rsi14") or 50.0)
        atr_v = max(0.5, float(f.get("atr14") or ltp * 0.008))
        if ema20 > ema50 and abs(ltp - ema20) / ema20 <= 0.006 and 42 <= rsi14 <= 58:
            sl = round(ema20 - 1.2 * atr_v, 2)
            t1 = round(ltp + 2.4 * abs(ltp - sl), 2)
            return StrategyEvaluation(self.strategy_name, self.family, "ENTER", symbol, self.asset_type, Side.BUY, self.timeframe, ltp, sl, t1, round(t1 * 1.01, 2), self._size_qty(ltp, sl, self.max_risk_inr), self.max_risk_inr, [r.value for r in self.suitable_regimes], f"RVOL >= {self.min_rvol}", self.exit_rules, ["Break below EMA50"], 78.0, "Controlled pullback to rising EMA20.")
        return self._wait(symbol, "No clean EMA20 pullback setup.")


class ReversalStrategy(BaseStrategyModule):
    strategy_name = "EXTREME_RSI_REVERSAL"
    family = "REVERSAL"
    timeframe = "15m"
    suitable_regimes = [MarketRegime.SIDEWAYS, MarketRegime.WEAK_BULLISH, MarketRegime.WEAK_BEARISH]
    min_rvol = 1.2
    max_risk_inr = 1000.0

    def _evaluate_setup(self, symbol: str, f: Dict[str, Any], regime: MarketRegime) -> StrategyEvaluation:
        ltp, rsi14 = float(f["ltp"]), float(f.get("rsi14") or 50.0)
        atr_v = max(0.5, float(f.get("atr14") or ltp * 0.008))
        bb_low = float(f.get("bb_lower") or 0.0)
        bb_high = float(f.get("bb_upper") or 0.0)
        if rsi14 <= 28 and (bb_low == 0 or ltp <= bb_low * 1.003):
            sl = round(ltp - 1.2 * atr_v, 2)
            t1 = round(ltp + 2.2 * abs(ltp - sl), 2)
            return StrategyEvaluation(self.strategy_name, self.family, "ENTER", symbol, self.asset_type, Side.BUY, self.timeframe, ltp, sl, t1, round(t1 * 1.01, 2), self._size_qty(ltp, sl, self.max_risk_inr), self.max_risk_inr, [r.value for r in self.suitable_regimes], f"RVOL >= {self.min_rvol}", self.exit_rules, ["New swing low below SL"], 75.0, "Oversold Bollinger + RSI reversal.")
        if rsi14 >= 74 and (bb_high == 0 or ltp >= bb_high * 0.997):
            sl = round(ltp + 1.2 * atr_v, 2)
            t1 = round(ltp - 2.2 * abs(sl - ltp), 2)
            return StrategyEvaluation(self.strategy_name, self.family, "ENTER", symbol, self.asset_type, Side.SELL, self.timeframe, ltp, sl, t1, round(t1 * 0.99, 2), self._size_qty(ltp, sl, self.max_risk_inr), self.max_risk_inr, [r.value for r in self.suitable_regimes], f"RVOL >= {self.min_rvol}", self.exit_rules, ["New swing high above SL"], 75.0, "Overbought Bollinger + RSI reversal.")
        return self._wait(symbol, "RSI not at reversal extreme.")


class MomentumStrategy(BaseStrategyModule):
    strategy_name = "MACD_RVOL_MOMENTUM"
    family = "MOMENTUM"
    timeframe = "15m"
    suitable_regimes = [MarketRegime.STRONG_BULLISH, MarketRegime.STRONG_BEARISH]
    min_rvol = 1.5
    max_risk_inr = 1500.0

    def _evaluate_setup(self, symbol: str, f: Dict[str, Any], regime: MarketRegime) -> StrategyEvaluation:
        ltp = float(f["ltp"])
        macd_hist = float(f.get("macd_hist") or 0.0)
        vwap_v = float(f.get("vwap") or ltp)
        atr_v = max(0.5, float(f.get("atr14") or ltp * 0.008))
        if regime == MarketRegime.STRONG_BULLISH and macd_hist > 0 and ltp > vwap_v:
            sl = round(max(vwap_v - 0.5 * atr_v, ltp - 1.5 * atr_v), 2)
            t1 = round(ltp + 2.2 * abs(ltp - sl), 2)
            return StrategyEvaluation(self.strategy_name, self.family, "ENTER", symbol, self.asset_type, Side.BUY, self.timeframe, ltp, sl, t1, round(t1 * 1.01, 2), self._size_qty(ltp, sl, self.max_risk_inr), self.max_risk_inr, [r.value for r in self.suitable_regimes], f"RVOL >= {self.min_rvol}", self.exit_rules, ["MACD histogram turns negative"], 83.0, "Strong momentum above VWAP with MACD>0.")
        if regime == MarketRegime.STRONG_BEARISH and macd_hist < 0 and ltp < vwap_v:
            sl = round(min(vwap_v + 0.5 * atr_v, ltp + 1.5 * atr_v), 2)
            t1 = round(ltp - 2.2 * abs(sl - ltp), 2)
            return StrategyEvaluation(self.strategy_name, self.family, "ENTER", symbol, self.asset_type, Side.SELL, self.timeframe, ltp, sl, t1, round(t1 * 0.99, 2), self._size_qty(ltp, sl, self.max_risk_inr), self.max_risk_inr, [r.value for r in self.suitable_regimes], f"RVOL >= {self.min_rvol}", self.exit_rules, ["MACD histogram turns positive"], 83.0, "Strong bearish momentum below VWAP.")
        return self._wait(symbol, "Momentum criteria unmet.")


class MeanReversionStrategy(BaseStrategyModule):
    strategy_name = "BB_VWAP_MEAN_REVERSION"
    family = "MEAN_REVERSION"
    timeframe = "15m"
    suitable_regimes = [MarketRegime.SIDEWAYS, MarketRegime.LOW_VOLATILITY]
    min_rvol = 0.9
    max_risk_inr = 1000.0

    def _evaluate_setup(self, symbol: str, f: Dict[str, Any], regime: MarketRegime) -> StrategyEvaluation:
        ltp = float(f["ltp"])
        vwap_v = float(f.get("vwap") or ltp)
        adx_v = float(f.get("adx14") or 25.0)
        atr_v = max(0.5, float(f.get("atr14") or ltp * 0.008))
        if adx_v > 22.0:
            return self._wait(symbol, f"ADX {adx_v:.1f} > 22: market is trending, skip mean reversion.")
        dev = (ltp - vwap_v) / vwap_v if vwap_v > 0 else 0.0
        if dev <= -0.012:
            sl = round(ltp - 1.0 * atr_v, 2)
            return StrategyEvaluation(self.strategy_name, self.family, "ENTER", symbol, self.asset_type, Side.BUY, self.timeframe, ltp, sl, round(vwap_v, 2), round(vwap_v * 1.005, 2), self._size_qty(ltp, sl, self.max_risk_inr), self.max_risk_inr, [r.value for r in self.suitable_regimes], f"RVOL >= {self.min_rvol}", self.exit_rules, ["ADX spikes > 25"], 74.0, "Discounted below VWAP in sideways regime.")
        if dev >= 0.012:
            sl = round(ltp + 1.0 * atr_v, 2)
            return StrategyEvaluation(self.strategy_name, self.family, "ENTER", symbol, self.asset_type, Side.SELL, self.timeframe, ltp, sl, round(vwap_v, 2), round(vwap_v * 0.995, 2), self._size_qty(ltp, sl, self.max_risk_inr), self.max_risk_inr, [r.value for r in self.suitable_regimes], f"RVOL >= {self.min_rvol}", self.exit_rules, ["ADX spikes > 25"], 74.0, "Extended above VWAP in sideways regime.")
        return self._wait(symbol, "Price too close to VWAP for mean reversion.")


class IntradayStrategy(BaseStrategyModule):
    strategy_name = "VWAP_INTRADAY_ORB"
    family = "INTRADAY"
    timeframe = "15m"
    suitable_regimes = [MarketRegime.STRONG_BULLISH, MarketRegime.WEAK_BULLISH, MarketRegime.STRONG_BEARISH, MarketRegime.WEAK_BEARISH]
    min_rvol = 1.2
    max_risk_inr = 1500.0

    def _evaluate_setup(self, symbol: str, f: Dict[str, Any], regime: MarketRegime) -> StrategyEvaluation:
        ltp = float(f["ltp"])
        vwap_v = float(f.get("vwap") or ltp)
        ema20 = float(f.get("ema20") or ltp)
        atr_v = max(0.5, float(f.get("atr14") or ltp * 0.008))
        if ltp > vwap_v and ltp > ema20 and regime in (MarketRegime.STRONG_BULLISH, MarketRegime.WEAK_BULLISH):
            sl = round(ltp - 1.2 * atr_v, 2)
            t1 = round(ltp + 2.4 * atr_v, 2)
            return StrategyEvaluation(self.strategy_name, self.family, "ENTER", symbol, self.asset_type, Side.BUY, self.timeframe, ltp, sl, t1, round(ltp + 3.6 * atr_v, 2), self._size_qty(ltp, sl, self.max_risk_inr), self.max_risk_inr, [r.value for r in self.suitable_regimes], f"RVOL >= {self.min_rvol}", self.exit_rules, ["14:50 IST entry cutoff", "Close below VWAP"], 80.0, "Intraday long above VWAP & EMA20.")
        if ltp < vwap_v and ltp < ema20 and regime in (MarketRegime.STRONG_BEARISH, MarketRegime.WEAK_BEARISH):
            sl = round(ltp + 1.2 * atr_v, 2)
            t1 = round(ltp - 2.4 * atr_v, 2)
            return StrategyEvaluation(self.strategy_name, self.family, "ENTER", symbol, self.asset_type, Side.SELL, self.timeframe, ltp, sl, t1, round(ltp - 3.6 * atr_v, 2), self._size_qty(ltp, sl, self.max_risk_inr), self.max_risk_inr, [r.value for r in self.suitable_regimes], f"RVOL >= {self.min_rvol}", self.exit_rules, ["14:50 IST entry cutoff", "Close above VWAP"], 80.0, "Intraday short below VWAP & EMA20.")
        return self._wait(symbol, "Intraday VWAP/EMA confluence unmet.")


class ScalpingStrategy(BaseStrategyModule):
    strategy_name = "MICRO_VWAP_SCALP"
    family = "SCALPING"
    timeframe = "5m"
    suitable_regimes = [MarketRegime.STRONG_BULLISH, MarketRegime.WEAK_BULLISH, MarketRegime.STRONG_BEARISH, MarketRegime.WEAK_BEARISH, MarketRegime.SIDEWAYS]
    min_rvol = 1.6
    max_risk_inr = 750.0
    exit_rules = "Tight 1:1.8 scalp target or 15:00 IST square-off."

    def _evaluate_setup(self, symbol: str, f: Dict[str, Any], regime: MarketRegime) -> StrategyEvaluation:
        ltp = float(f["ltp"])
        spread_bps = float(f.get("spread_bps") or 5.0)
        if spread_bps > 15.0:
            return self._wait(symbol, f"Spread {spread_bps:.1f} bps too wide for scalping.")
        vwap_v = float(f.get("vwap") or ltp)
        atr_v = max(0.3, float(f.get("atr14") or ltp * 0.004))
        if ltp > vwap_v and float(f.get("rsi14") or 50) > 60:
            sl = round(ltp - 0.7 * atr_v, 2)
            t1 = round(ltp + 1.3 * atr_v, 2)
            return StrategyEvaluation(self.strategy_name, self.family, "ENTER", symbol, self.asset_type, Side.BUY, self.timeframe, ltp, sl, t1, round(ltp + 1.8 * atr_v, 2), self._size_qty(ltp, sl, self.max_risk_inr), self.max_risk_inr, [r.value for r in self.suitable_regimes], "RVOL >= 1.6 & spread <= 15 bps", self.exit_rules, ["Spread widens > 20 bps"], 76.0, "High-liquidity 5m momentum scalp.")
        return self._wait(symbol, "No high-velocity scalp setup.")


class SwingTradingStrategy(BaseStrategyModule):
    strategy_name = "SWING_TREND_DELIVERY"
    family = "SWING_TRADING"
    asset_type = AssetType.EQUITY_SWING
    timeframe = "1d"
    suitable_regimes = [MarketRegime.STRONG_BULLISH, MarketRegime.WEAK_BULLISH]
    min_rvol = 1.0
    max_risk_inr = RISK_POLICY.SWING_MAX_RISK_PER_TRADE
    exit_rules = "Hold across sessions until SL or 1:2–1:3 target (₹6,000–₹9,000)."

    def _evaluate_setup(self, symbol: str, f: Dict[str, Any], regime: MarketRegime) -> StrategyEvaluation:
        ltp, ema20, ema50 = float(f["ltp"]), float(f["ema20"]), float(f["ema50"])
        atr_v = max(1.0, float(f.get("atr14") or ltp * 0.015))
        if ltp > ema20 > ema50 and 50 <= float(f.get("rsi14") or 50) <= 68:
            sl = round(ltp - 1.8 * atr_v, 2)
            rps = abs(ltp - sl)
            t1 = round(ltp + 2.2 * rps, 2)
            t2 = round(ltp + 3.0 * rps, 2)
            return StrategyEvaluation(self.strategy_name, self.family, "ENTER", symbol, self.asset_type, Side.BUY, self.timeframe, ltp, sl, t1, t2, self._size_qty(ltp, sl, self.max_risk_inr), self.max_risk_inr, [r.value for r in self.suitable_regimes], f"RVOL >= {self.min_rvol}", self.exit_rules, ["Daily close below EMA50"], 84.0, "Multi-day swing uptrend with 1:2.2+ R:R.")
        return self._wait(symbol, "Swing trend/RSI filter unmet.")


class DefinedRiskOptionsStrategy(BaseStrategyModule):
    strategy_name = "DEFINED_RISK_VERTICAL_SPREAD"
    family = "DEFINED_RISK_OPTIONS"
    asset_type = AssetType.OPTIONS
    timeframe = "15m"
    suitable_regimes = [MarketRegime.STRONG_BULLISH, MarketRegime.WEAK_BULLISH, MarketRegime.STRONG_BEARISH, MarketRegime.WEAK_BEARISH, MarketRegime.HIGH_VOLATILITY]
    min_rvol = 0.0
    max_risk_inr = RISK_POLICY.COMBINED_INTRADAY_OPTIONS_DAILY_RISK
    exit_rules = "Defined max loss; exit at 50-70% max profit, SL, or 15:00 IST."

    def _evaluate_setup(self, symbol: str, f: Dict[str, Any], regime: MarketRegime) -> StrategyEvaluation:
        if not f.get("is_fo_eligible", False):
            return self._wait(symbol, f"{symbol} is not F&O eligible — NO_TRADE.")
        if not f.get("option_chain_valid", False):
            return self._wait(symbol, "Valid live/delayed option chain unavailable.")
        side = Side.BUY if regime in (MarketRegime.STRONG_BULLISH, MarketRegime.WEAK_BULLISH) else Side.SELL
        spread_name = "BULL_CALL_SPREAD" if side == Side.BUY else "BEAR_PUT_SPREAD"
        ltp = float(f.get("ltp") or 100.0)
        return StrategyEvaluation(f"{self.strategy_name}:{spread_name}", self.family, "ENTER", symbol, self.asset_type, side, self.timeframe, ltp, round(ltp * 0.6, 2), round(ltp * 1.8, 2), round(ltp * 2.2, 2), 1, min(self.max_risk_inr, float(f.get("max_theoretical_loss") or 1500.0)), [r.value for r in self.suitable_regimes], "Chain OI >= 1000 & spread <= 8%", self.exit_rules, ["Unhedged leg prohibited", "14:50 IST cutoff"], 80.0, f"Defined-risk {spread_name} validated against chain.")


ALL_STRATEGY_MODULES: List[BaseStrategyModule] = [
    TrendFollowingStrategy(),
    BreakoutStrategy(),
    BreakdownStrategy(),
    PullbackStrategy(),
    ReversalStrategy(),
    MomentumStrategy(),
    MeanReversionStrategy(),
    IntradayStrategy(),
    ScalpingStrategy(),
    SwingTradingStrategy(),
    DefinedRiskOptionsStrategy(),
]


def run_strategy_suite(symbol: str, features: Dict[str, Any], regime: MarketRegime) -> Dict[str, Any]:
    """Evaluates all 11 strategy families and returns selected setup or WAIT/NO_TRADE."""
    evaluations = [m.evaluate(symbol, features, regime) for m in ALL_STRATEGY_MODULES]
    entries = [e for e in evaluations if e.decision == "ENTER" and e.recommended_qty > 0]
    entries.sort(key=lambda e: e.quality_score, reverse=True)
    best = entries[0] if entries else None
    return {
        "symbol": symbol,
        "regime": regime.value,
        "selected": best.to_dict() if best else None,
        "decision": best.decision if best else "NO_TRADE",
        "evaluated_count": len(evaluations),
        "evaluations": [e.to_dict() for e in evaluations],
    }
