"""Independent Stock Scanner Agent for StockYari V4.

Scans NSE equities for breakouts, volume spikes, momentum, and price action.
Produces ranked stock alerts with entry, stop-loss, targets, R:R, and reasoning.
Strictly blocks DEMO_SAMPLE / CACHED / UNAVAILABLE data.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List

from app.models.schemas import DataStatus, MarketDataRecord
from app.strategies.indicators import atr, ema, rsi, vwap


@dataclass
class ScannerConfig:
    timeframe: str = "15m"
    min_candles: int = 20
    min_rvol_spike: float = 1.6
    min_quality_score: float = 68.0
    high_quality_alert_threshold: float = 82.0


class StockScannerAgent:
    """Dedicated NSE Stock Scanner Agent (distinct from Intraday/Swing/Options execution engines)."""

    agent_name: str = "Stock Scanner Agent"

    def __init__(self, config: ScannerConfig | None = None):
        self.config = config or ScannerConfig()

    def scan(
        self,
        quotes: Dict[str, MarketDataRecord],
        historical_by_symbol: Dict[str, Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        alerts: List[Dict[str, Any]] = []
        for sym, q in quotes.items():
            if sym in ("NIFTY", "BANKNIFTY", "INDIAVIX"):
                continue
            if q.ltp <= 0 or q.status not in (DataStatus.LIVE, DataStatus.DELAYED):
                continue
            hist = historical_by_symbol.get(sym) or {}
            if hist.get("data_status") not in ("LIVE", "DELAYED"):
                continue
            candles = hist.get("candles") or []
            if len(candles) < self.config.min_candles:
                continue

            closes = [float(c["close"]) for c in candles]
            highs = [float(c["high"]) for c in candles]
            lows = [float(c["low"]) for c in candles]
            opens = [float(c.get("open", c["close"])) for c in candles]
            volumes = [int(c.get("volume", 0)) for c in candles]

            e9 = ema(closes, 9)
            e21 = ema(closes, 21)
            r14 = rsi(closes, 14)
            cur_atr = max(atr(highs, lows, closes, 14), q.ltp * 0.005)
            cur_vwap = vwap(closes, volumes) if sum(volumes) > 0 else q.ltp
            avg_vol = sum(volumes[-20:]) / max(1, min(20, len(volumes)))
            rvol = round(volumes[-1] / avg_vol, 2) if avg_vol > 0 else 1.0

            prior_high = max(highs[-20:-1])
            prior_low = min(lows[-20:-1])
            body_pct = abs(closes[-1] - opens[-1]) / max(0.01, highs[-1] - lows[-1])

            tags: List[str] = []
            if q.ltp > prior_high:
                tags.append("BREAKOUT")
            elif q.ltp < prior_low:
                tags.append("BREAKDOWN")
            if rvol >= self.config.min_rvol_spike:
                tags.append("VOLUME_SPIKE")
            if (e9 > e21 and r14 >= 55) or (e9 < e21 and r14 <= 45):
                tags.append("MOMENTUM")
            if body_pct >= 0.6:
                tags.append("PRICE_ACTION")

            if not tags:
                continue

            bullish = (e9 >= e21 and q.ltp >= cur_vwap) or ("BREAKOUT" in tags)
            bias = "BULLISH" if bullish else "BEARISH"
            side = "BUY" if bullish else "SELL"
            sl = round(q.ltp - cur_atr * 1.2 if bullish else q.ltp + cur_atr * 1.2, 2)
            risk = max(0.5, abs(q.ltp - sl))
            tgt = round(q.ltp + risk * 2.2 if bullish else q.ltp - risk * 2.2, 2)
            rr = round(abs(tgt - q.ltp) / risk, 2)

            score = 62.0 + len(tags) * 7.5 + min(12.0, max(0.0, (rvol - 1.0) * 6.0))
            score = round(min(97.0, score), 2)
            if score < self.config.min_quality_score:
                continue

            alerts.append({
                "agent_name": self.agent_name,
                "symbol": sym,
                "ltp": q.ltp,
                "data_status": q.status.value,
                "timeframe": self.config.timeframe,
                "bias": bias,
                "side": side,
                "ema_9": round(e9, 2),
                "ema_21": round(e21, 2),
                "rsi_14": round(r14, 2),
                "atr_14": round(cur_atr, 2),
                "vwap": round(cur_vwap, 2),
                "rvol": rvol,
                "signal_tags": tags,
                "suggested_strategy": f"SCANNER_{'_'.join(tags[:2])}",
                "entry_price": round(q.ltp, 2),
                "stop_loss": sl,
                "target_price": tgt,
                "risk_reward": rr,
                "quality_score": score,
                "reasoning": f"Signals={','.join(tags)} | RVOL={rvol}x | EMA9={e9:.2f} vs EMA21={e21:.2f} | RSI={r14:.1f}",
            })

        return sorted(alerts, key=lambda x: x["quality_score"], reverse=True)
