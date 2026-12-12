from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.models.schemas import AssetType, DataStatus, MarketDataRecord, Side
from app.strategies.indicators import atr, ema, rsi, vwap

IST = ZoneInfo("Asia/Kolkata")

INTRADAY_STRATEGIES = [
    "ORB", "ORB_RETEST", "VWAP_BREAKOUT", "VWAP_PULLBACK",
    "RVOL_MOMENTUM", "HOD_BREAKOUT", "LOD_BREAKDOWN",
    "MOMENTUM_CONTINUATION", "TREND_PULLBACK", "GAP_AND_GO",
    "VOLUME_EXPANSION", "CONFIRMED_REVERSAL"
]


@dataclass
class IntradayConfig:
    timeframe: str = "15m"
    min_rvol: float = 1.5
    max_spread_pct: float = 0.25
    min_rr: float = 1.8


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
            "agent_name": "Intraday Agent",
            "timeframe": "15m",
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
            "agent_name": "Intraday Agent",
            "timeframe": "15m",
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


class IntradayAgent:
    """Independent Intraday Strategy Engine."""

    agent_name: str = "Intraday Agent"

    def __init__(self, config: Optional[IntradayConfig] = None):
        self.config = config or IntradayConfig()

    def analyze_symbol(
        self,
        symbol: str,
        quote: MarketDataRecord,
        candles: List[Dict[str, Any]],
        now_ist: Optional[datetime] = None,
    ) -> Optional[Dict[str, Any]]:
        if quote.ltp <= 0 or quote.status not in (DataStatus.LIVE, DataStatus.DELAYED):
            return None
        if len(candles) < 5:
            return None

        closes = [float(c["close"]) for c in candles]
        highs = [float(c["high"]) for c in candles]
        lows = [float(c["low"]) for c in candles]
        volumes = [int(c.get("volume", 0)) for c in candles]
        avg_vol = sum(volumes[-20:]) / max(1, min(len(volumes), 20))
        or_high = max(highs[:3]) if len(highs) >= 3 else highs[0]
        or_low = min(lows[:3]) if len(lows) >= 3 else lows[0]
        spread_pct = ((quote.ask - quote.bid) / quote.ltp * 100.0) if (quote.ask is not None and quote.bid is not None and quote.ask > quote.bid > 0) else 0.05

        setup = evaluate_intraday_setup(
            symbol=symbol,
            closes=closes,
            highs=highs,
            lows=lows,
            volumes=volumes,
            or_high=or_high,
            or_low=or_low,
            avg_volume=avg_vol,
            bid_ask_spread_pct=spread_pct,
        )
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        now_tag = now.strftime("%Y%m%d%H%M")
        if setup:
            q_score = float(setup.get("quality_score", 75))
            return {
                "proposal_id": f"AUTO-INT-{symbol}-{now_tag}",
                "agent_name": self.agent_name,
                "timeframe": self.config.timeframe,
                "symbol": symbol,
                "asset_type": AssetType.EQUITY_INTRADAY,
                "side": Side(setup["side"]),
                "strategy_name": setup["strategy_name"],
                "entry_price": quote.ltp,
                "stop_loss": setup["stop_loss"],
                "target_price": setup["target_price"],
                "quality_score": q_score,
                "score": q_score,
                "reasoning": f"{setup['strategy_name']} RVOL={setup['rvol']} RSI={setup['rsi']}",
            }

        ema_fast = sum(closes[-5:]) / 5.0
        ema_slow = sum(closes[-15:]) / min(len(closes), 15)
        momentum = (closes[-1] - closes[-5]) / closes[-5] if closes[-5] > 0 else 0.0
        if ema_fast > ema_slow and momentum > 0.001 and spread_pct <= self.config.max_spread_pct:
            sl = round(quote.ltp * 0.992, 2)
            tgt = round(quote.ltp * 1.018, 2)
            q_score = round(min(92.0, 70.0 + momentum * 1000), 2)
            return {
                "proposal_id": f"AUTO-INT-{symbol}-{now_tag}",
                "agent_name": self.agent_name,
                "timeframe": self.config.timeframe,
                "symbol": symbol,
                "asset_type": AssetType.EQUITY_INTRADAY,
                "side": Side.BUY,
                "strategy_name": "INTRADAY_VWAP_MOMENTUM",
                "entry_price": quote.ltp,
                "stop_loss": sl,
                "target_price": tgt,
                "quality_score": q_score,
                "score": q_score,
                "reasoning": f"EMA5 ({ema_fast:.2f}) > EMA15 ({ema_slow:.2f}), momentum +{momentum*100:.2f}%",
            }
        return None
