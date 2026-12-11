from typing import Dict, List, Optional
from app.strategies.indicators import ema, rsi, atr, vwap

INTRADAY_STRATEGIES = [
    "ORB", "ORB_RETEST", "VWAP_BREAKOUT", "VWAP_PULLBACK",
    "RVOL_MOMENTUM", "HOD_BREAKOUT", "LOD_BREAKDOWN",
    "MOMENTUM_CONTINUATION", "TREND_PULLBACK", "GAP_AND_GO",
    "VOLUME_EXPANSION", "CONFIRMED_REVERSAL"
]

def evaluate_intraday_setup(
    symbol: str,
    closes: List[float],
    highs: List[float],
    lows: List[float],
    volumes: List[int],
    or_high: float,
    or_low: float,
    avg_volume: float,
    bid_ask_spread_pct: float = 0.05,
) -> Optional[Dict]:
    """Evaluates intraday momentum, ORB, VWAP, and liquidity filters."""
    if len(closes) < 5 or bid_ask_spread_pct > 0.25:
        return None
    ltp = closes[-1]
    cur_vol = volumes[-1]
    rvol = round(cur_vol / avg_volume, 2) if avg_volume > 0 else 1.0
    cur_vwap = vwap(closes, volumes)
    cur_rsi = rsi(closes)
    cur_atr = atr(highs, lows, closes)
    ema9 = ema(closes, 9)
    ema20 = ema(closes, 20)

    if ltp > or_high and ltp > cur_vwap and rvol >= 1.5 and cur_rsi > 55 and ema9 >= ema20:
        sl = round(min(cur_vwap, ltp - max(cur_atr, ltp * 0.005)), 2)
        risk = max(0.5, ltp - sl)
        return {
            "symbol": symbol,
            "strategy_name": "ORB" if rvol < 2.0 else "RVOL_MOMENTUM",
            "side": "BUY",
            "entry_price": ltp,
            "stop_loss": sl,
            "target_price": round(ltp + risk * 2.0, 2),
            "rvol": rvol,
            "vwap": cur_vwap,
            "rsi": cur_rsi,
            "quality_score": min(95, int(70 + rvol * 8)),
        }
    if ltp < or_low and ltp < cur_vwap and rvol >= 1.5 and cur_rsi < 45 and ema9 <= ema20:
        sl = round(max(cur_vwap, ltp + max(cur_atr, ltp * 0.005)), 2)
        risk = max(0.5, sl - ltp)
        return {
            "symbol": symbol,
            "strategy_name": "LOD_BREAKDOWN",
            "side": "SELL",
            "entry_price": ltp,
            "stop_loss": sl,
            "target_price": round(ltp - risk * 2.0, 2),
            "rvol": rvol,
            "vwap": cur_vwap,
            "rsi": cur_rsi,
            "quality_score": min(95, int(70 + rvol * 8)),
        }
    return None
