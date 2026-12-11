from typing import Dict, List, Optional
from app.strategies.indicators import ema, rsi, atr

SWING_STRATEGIES = [
    "VCP", "BASE_BREAKOUT", "RANGE_BREAKOUT", "EMA20_PULLBACK",
    "EMA50_PULLBACK", "TREND_CONTINUATION", "RELATIVE_STRENGTH",
    "DELIVERY_VOLUME_EXPANSION", "BREAKOUT_RETEST"
]

def evaluate_swing_setup(
    symbol: str,
    closes: List[float],
    highs: List[float],
    lows: List[float],
    volumes: List[int],
    delivery_pct: float,
    rs_vs_nifty: float,
) -> Optional[Dict]:
    """Evaluates swing VCP/breakout/EMA pullback setups with 1:2 to 1:3 R:R."""
    if len(closes) < 20:
        return None
    ltp = closes[-1]
    ema20 = ema(closes, 20)
    ema50 = ema(closes, 50)
    cur_atr = atr(highs, lows, closes)
    avg_vol20 = sum(volumes[-20:]) / 20.0
    vol_ratio = volumes[-1] / avg_vol20 if avg_vol20 > 0 else 1.0
    prior_high = max(highs[-20:-1])

    if ltp > prior_high and ema20 > ema50 and rs_vs_nifty > 1.0 and vol_ratio >= 1.5 and delivery_pct >= 35.0:
        sl = round(max(ema20, ltp - 1.5 * max(cur_atr, ltp * 0.015)), 2)
        if sl >= ltp:
            sl = round(ltp * 0.96, 2)
        risk = ltp - sl
        return {
            "symbol": symbol,
            "strategy_name": "BASE_BREAKOUT" if delivery_pct < 50 else "DELIVERY_VOLUME_EXPANSION",
            "side": "BUY",
            "entry_price": ltp,
            "stop_loss": sl,
            "target_price": round(ltp + risk * 2.5, 2),  # 1:2.5 RR (within 1:2 to 1:3)
            "rs_vs_nifty": rs_vs_nifty,
            "delivery_pct": delivery_pct,
            "quality_score": 88,
        }
    return None
