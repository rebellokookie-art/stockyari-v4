"""Independent Stock Scanner Agent for NSE Equities.

Scans NSE stocks on verified LIVE/DELAYED candles for breakouts, volume surges,
momentum alignment, and clean price-action structure, producing ranked alerts
with explicit entry, stop-loss, dual targets, and transparent reasoning.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.models.schemas import DataStatus, MarketDataRecord
from app.strategies.indicators import atr, ema, rsi

IST = ZoneInfo("Asia/Kolkata")


class StockScannerAgent:
    AGENT_NAME = "Stock Scanner Agent"

    def __init__(self, min_rvol: float = 1.4, min_score: float = 65.0):
        self.min_rvol = float(min_rvol)
        self.min_score = float(min_score)

    @staticmethod
    def _compute_vwap(candles: List[Dict[str, Any]]) -> float:
        num = 0.0
        den = 0.0
        for c in candles[-20:]:
            typical = (float(c["high"]) + float(c["low"]) + float(c["close"])) / 3.0
            vol = max(0.0, float(c.get("volume") or 0.0))
            num += typical * vol
            den += vol
        return num / den if den > 0 else float(candles[-1]["close"])

    def scan_symbol(
        self,
        symbol: str,
        quote: MarketDataRecord,
        candles: List[Dict[str, Any]],
        data_status: str,
        now_ist: Optional[datetime] = None,
    ) -> Optional[Dict[str, Any]]:
        """Evaluate a single symbol independently. Strictly blocks CACHED/SAMPLE/UNAVAILABLE feeds."""
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        if quote.status not in (DataStatus.LIVE, DataStatus.DELAYED) or quote.ltp <= 0:
            return None
        if str(data_status).upper() not in ("LIVE", "DELAYED"):
            return None
        if len(candles) < 22:
            return None

        closes = [float(c["close"]) for c in candles]
        highs = [float(c["high"]) for c in candles]
        lows = [float(c["low"]) for c in candles]
        vols = [max(0.0, float(c.get("volume") or 0.0)) for c in candles]

        ltp = float(quote.ltp)
        e9 = ema(closes, 9)
        e21 = ema(closes, 21)
        r14 = rsi(closes, 14)
        a14 = max(atr(highs, lows, closes, 14), ltp * 0.004)
        vwap_val = self._compute_vwap(candles)

        prior_20_high = max(highs[-21:-1])
        prior_20_low = min(lows[-21:-1])
        avg_vol = sum(vols[-21:-1]) / 20.0 if len(vols) >= 21 else 0.0
        curr_vol = vols[-1]
        rvol = (curr_vol / avg_vol) if avg_vol > 0 else 1.0

        bullish_breakout = ltp > prior_20_high and e9 > e21 and ltp >= vwap_val
        bearish_breakout = ltp < prior_20_low and e9 < e21 and ltp <= vwap_val
        bullish_momentum = e9 > e21 and ltp > vwap_val and 55.0 <= r14 <= 78.0 and rvol >= self.min_rvol
        bearish_momentum = e9 < e21 and ltp < vwap_val and 22.0 <= r14 <= 45.0 and rvol >= self.min_rvol

        if not (bullish_breakout or bearish_breakout or bullish_momentum or bearish_momentum):
            return None

        if bullish_breakout or bullish_momentum:
            direction = "BUY"
            breakout_type = "20_BAR_HIGH_BREAKOUT" if bullish_breakout else "VOLUME_MOMENTUM_SURGE"
            sl = round(ltp - 1.25 * a14, 2)
            risk_unit = max(0.05, ltp - sl)
            target_1 = round(ltp + 2.0 * risk_unit, 2)
            target_2 = round(ltp + 3.0 * risk_unit, 2)
        else:
            direction = "SELL"
            breakout_type = "20_BAR_LOW_BREAKDOWN" if bearish_breakout else "BEARISH_VOLUME_SURGE"
            sl = round(ltp + 1.25 * a14, 2)
            risk_unit = max(0.05, sl - ltp)
            target_1 = round(ltp - 2.0 * risk_unit, 2)
            target_2 = round(ltp - 3.0 * risk_unit, 2)

        score = 62.0
        if bullish_breakout or bearish_breakout:
            score += 14.0
        if rvol >= 2.0:
            score += 12.0
        elif rvol >= self.min_rvol:
            score += 7.0
        if (direction == "BUY" and r14 >= 60.0) or (direction == "SELL" and r14 <= 40.0):
            score += 6.0
        score = round(min(98.0, score), 2)
        if score < self.min_score:
            return None

        reasoning = (
            f"{breakout_type} | LTP={ltp:.2f}, VWAP={vwap_val:.2f}, EMA9={e9:.2f}/EMA21={e21:.2f}, "
            f"RSI14={r14:.1f}, RVOL={rvol:.2f}x"
        )
        return {
            "alert_id": f"SCAN-{symbol.upper()}-{now.strftime('%Y%m%d%H%M')}",
            "agent_name": self.AGENT_NAME,
            "symbol": symbol.upper(),
            "direction": direction,
            "timeframe": "15m",
            "breakout_type": breakout_type,
            "entry_price": round(ltp, 2),
            "stop_loss": sl,
            "target_1": target_1,
            "target_2": target_2,
            "risk_reward": round((abs(target_1 - ltp) / risk_unit), 2),
            "rvol": round(rvol, 2),
            "rsi_14": round(r14, 2),
            "ema_9": round(e9, 2),
            "ema_21": round(e21, 2),
            "vwap": round(vwap_val, 2),
            "quality_score": score,
            "data_status": quote.status.value,
            "provider": quote.source,
            "reasoning": reasoning,
            "timestamp": now.isoformat(),
        }

    def scan_universe(
        self,
        quotes: Dict[str, MarketDataRecord],
        candles_by_symbol: Dict[str, Dict[str, Any]],
        now_ist: Optional[datetime] = None,
    ) -> List[Dict[str, Any]]:
        alerts: List[Dict[str, Any]] = []
        for sym, q in quotes.items():
            if sym.upper() in ("NIFTY", "BANKNIFTY", "INDIAVIX"):
                continue
            hist = candles_by_symbol.get(sym.upper()) or candles_by_symbol.get(sym)
            if not hist:
                continue
            alert = self.scan_symbol(
                symbol=sym,
                quote=q,
                candles=hist.get("candles") or [],
                data_status=hist.get("data_status") or "UNAVAILABLE",
                now_ist=now_ist,
            )
            if alert:
                alerts.append(alert)
        alerts.sort(key=lambda a: a["quality_score"], reverse=True)
        return alerts
