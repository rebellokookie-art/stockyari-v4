from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.models.schemas import AssetType, DataStatus, MarketDataRecord, Side
from app.strategies.indicators import atr, ema, rsi

IST = ZoneInfo("Asia/Kolkata")

SWING_STRATEGIES = [
    "VCP", "BASE_BREAKOUT", "RANGE_BREAKOUT", "EMA20_PULLBACK",
    "EMA50_PULLBACK", "TREND_CONTINUATION", "RELATIVE_STRENGTH",
    "DELIVERY_VOLUME_EXPANSION", "BREAKOUT_RETEST"
]


@dataclass
class SwingConfig:
    timeframe: str = "1D"
    min_delivery_pct: float = 35.0
    min_rs_vs_nifty: float = 1.0
    min_rr: float = 2.0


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
            "agent_name": "Swing Trading Agent",
            "timeframe": "1D",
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


class SwingTradingAgent:
    """Independent Swing Trading Strategy Engine (multi-day, ₹3,000 max risk/trade)."""

    agent_name: str = "Swing Trading Agent"

    def __init__(self, config: Optional[SwingConfig] = None):
        self.config = config or SwingConfig()

    def analyze_symbol(
        self,
        symbol: str,
        quote: MarketDataRecord,
        sw_candles: List[Dict[str, Any]],
        nifty_closes: List[float],
        now_ist: Optional[datetime] = None,
    ) -> Optional[Dict[str, Any]]:
        if quote.ltp <= 0 or quote.status not in (DataStatus.LIVE, DataStatus.DELAYED):
            return None
        if len(sw_candles) < 20 or len(nifty_closes) < 20:
            return None

        last_candle = sw_candles[-1]
        delivery_pct_raw = last_candle.get("delivery_pct", last_candle.get("delivery_percentage"))
        if delivery_pct_raw is None:
            delivery_qty = last_candle.get("delivery_qty", last_candle.get("delivery_quantity"))
            traded_qty = last_candle.get("volume", last_candle.get("traded_quantity"))
            if delivery_qty is not None and traded_qty:
                delivery_pct_raw = (float(delivery_qty) / float(traded_qty)) * 100.0

        stock_base = float(sw_candles[-20]["close"])
        nifty_base = float(nifty_closes[-20])
        stock_last = float(sw_candles[-1]["close"])
        nifty_last = float(nifty_closes[-1])
        if delivery_pct_raw is None or min(stock_base, nifty_base, stock_last, nifty_last) <= 0:
            return None

        delivery_pct = float(delivery_pct_raw)
        rs_vs_nifty = (stock_last / stock_base) / (nifty_last / nifty_base)
        sw_setup = evaluate_swing_setup(
            symbol=symbol,
            closes=[float(c["close"]) for c in sw_candles],
            highs=[float(c["high"]) for c in sw_candles],
            lows=[float(c["low"]) for c in sw_candles],
            volumes=[int(c.get("volume", 0)) for c in sw_candles],
            delivery_pct=delivery_pct,
            rs_vs_nifty=rs_vs_nifty,
        )
        if not sw_setup:
            return None
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        now_tag = now.strftime("%Y%m%d%H%M")
        sw_score = float(sw_setup.get("quality_score", 80))
        return {
            "proposal_id": f"AUTO-SWG-{symbol}-{now_tag}",
            "agent_name": self.agent_name,
            "timeframe": self.config.timeframe,
            "symbol": symbol,
            "asset_type": AssetType.EQUITY_SWING,
            "side": Side(sw_setup["side"]),
            "strategy_name": sw_setup["strategy_name"],
            "entry_price": quote.ltp,
            "stop_loss": sw_setup["stop_loss"],
            "target_price": sw_setup["target_price"],
            "quality_score": sw_score,
            "score": sw_score,
            "reasoning": f"Swing {sw_setup['strategy_name']} RS={sw_setup['rs_vs_nifty']:.2f} Delivery={delivery_pct:.1f}%",
        }
