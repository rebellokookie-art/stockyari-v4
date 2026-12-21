"""Full-Market Stock Scanner Agent for NSE & BSE Equities, ETFs, and F&O Underlyings.

Scans the complete active instrument universe using two-stage batching and intelligent
candidate prioritisation on verified LIVE/DELAYED data, detecting:
- Breakouts and breakdowns
- Unusual volume
- Relative strength (vs NIFTY benchmark)
- Trend reversals
- Momentum
- Volatility expansion
- Sector rotation
- F&O opportunities (strictly only when has_fno=True)
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional, Set
from zoneinfo import ZoneInfo

from app.models.schemas import DataStatus, MarketDataRecord
from app.strategies.indicators import atr, ema, rsi

IST = ZoneInfo("Asia/Kolkata")

INDEX_EXCLUSIONS = {"NIFTY", "BANKNIFTY", "INDIAVIX", "FINNIFTY", "MIDCPNIFTY", "SENSEX", "BANKEX"}


@dataclass
class ScannerFilter:
    exchange: Optional[str] = None
    instrument_type: Optional[str] = None
    sector: Optional[str] = None
    min_price: Optional[float] = None
    max_price: Optional[float] = None
    min_volume: Optional[int] = None
    min_rvol: Optional[float] = None
    market_cap_tier: Optional[str] = None
    signal_types: Optional[List[str]] = None
    has_fno_only: bool = False
    page: int = 1
    page_size: int = 50


def scanner_row(quote: MarketDataRecord, candles: List[Dict[str, Any]], microstructure: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """One row of the app's scanner list, or None when there are too few candles."""
    closes = [c["close"] for c in candles]
    if len(closes) < 22:
        return None
    e9, e21 = ema(closes, 9), ema(closes, 21)
    bullish = e9 > e21
    return {
        "symbol": quote.symbol,
        "ltp": quote.ltp,
        "data_status": quote.status.value,
        "bias": "BULLISH" if bullish else "BEARISH",
        "ema_9": round(e9, 2),
        "ema_21": round(e21, 2),
        "rsi_14": round(rsi(closes, 14), 2),
        "suggested_strategy": "INTRADAY_VWAP_MOMENTUM" if abs(e9 - e21) / quote.ltp > 0.002 else "SWING_EMA_PULLBACK",
        "stop_loss": round(quote.ltp * (0.99 if bullish else 1.01), 2),
        "target_price": round(quote.ltp * (1.022 if bullish else 0.978), 2),
        "order_flow": microstructure.get("order_flow") or {},
        "volume_analysis": microstructure.get("volume_analysis") or {},
        "scanned_at": quote.received_timestamp.isoformat(),
    }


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

    @staticmethod
    def _compute_ema_series(closes: List[float], period: int) -> List[float]:
        if not closes:
            return []
        k = 2.0 / (period + 1)
        out = [closes[0]]
        for px in closes[1:]:
            out.append(px * k + out[-1] * (1.0 - k))
        return out

    def scan_symbol(
        self,
        symbol: str,
        quote: MarketDataRecord,
        candles: List[Dict[str, Any]],
        data_status: str,
        now_ist: Optional[datetime] = None,
        instrument_meta: Optional[Dict[str, Any]] = None,
        benchmark_return_pct: Optional[float] = None,
        sector_rotation_active: bool = False,
        min_rvol_override: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        """Evaluate a single symbol independently. Strictly blocks CACHED/SAMPLE/INVALID/UNAVAILABLE feeds."""
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        if quote.status not in (DataStatus.LIVE, DataStatus.DELAYED) or quote.ltp <= 0:
            return None
        if str(data_status).upper() not in ("LIVE", "DELAYED"):
            return None
        if instrument_meta is not None:
            if not instrument_meta.get("is_active", True) or not instrument_meta.get("is_valid", True):
                return None
        if len(candles) < 22:
            return None

        closes = [float(c["close"]) for c in candles]
        highs = [float(c["high"]) for c in candles]
        lows = [float(c["low"]) for c in candles]
        vols = [max(0.0, float(c.get("volume") or 0.0)) for c in candles]

        ltp = float(quote.ltp)
        e9_series = self._compute_ema_series(closes, 9)
        e21_series = self._compute_ema_series(closes, 21)
        e9 = e9_series[-1]
        e21 = e21_series[-1]
        prev_e9 = e9_series[-2]
        prev_e21 = e21_series[-2]
        r14 = rsi(closes, 14)
        a14 = max(atr(highs, lows, closes, 14), ltp * 0.004)
        a5 = atr(highs[-6:], lows[-6:], closes[-6:], 5) if len(closes) >= 6 else a14
        vwap_val = self._compute_vwap(candles)

        prior_20_high = max(highs[-21:-1])
        prior_20_low = min(lows[-21:-1])
        avg_vol = sum(vols[-21:-1]) / 20.0 if len(vols) >= 21 else 0.0
        curr_vol = vols[-1]
        rvol = (curr_vol / avg_vol) if avg_vol > 0 else 1.0
        eff_min_rvol = float(min_rvol_override) if min_rvol_override is not None else self.min_rvol

        # 1. Breakouts and Breakdowns
        bullish_breakout = ltp > prior_20_high and e9 > e21 and ltp >= vwap_val
        bearish_breakout = ltp < prior_20_low and e9 < e21 and ltp <= vwap_val

        # 2. Unusual Volume
        unusual_volume = rvol >= max(1.8, eff_min_rvol)

        # 3. Relative Strength vs benchmark
        sym_ret_pct = ((ltp - closes[-20]) / closes[-20]) * 100.0 if closes[-20] > 0 else 0.0
        rel_strength = (
            benchmark_return_pct is not None
            and (sym_ret_pct - benchmark_return_pct) >= 1.5
            and e9 > e21
        )

        # 4. Trend Reversals (fresh EMA9/21 crossover or RSI snapback)
        bullish_reversal = prev_e9 <= prev_e21 and e9 > e21 and ltp >= vwap_val
        bearish_reversal = prev_e9 >= prev_e21 and e9 < e21 and ltp <= vwap_val
        trend_reversal = bullish_reversal or bearish_reversal

        # 5. Momentum
        bullish_momentum = e9 > e21 and ltp > vwap_val and 55.0 <= r14 <= 78.0 and rvol >= eff_min_rvol
        bearish_momentum = e9 < e21 and ltp < vwap_val and 22.0 <= r14 <= 45.0 and rvol >= eff_min_rvol

        # 6. Volatility Expansion
        last_range = highs[-1] - lows[-1]
        volatility_expansion = (last_range > 1.45 * a14) or (a5 > 1.35 * a14)

        signals: List[str] = []
        if bullish_breakout:
            signals.append("BREAKOUT")
        if bearish_breakout:
            signals.append("BREAKDOWN")
        if unusual_volume:
            signals.append("UNUSUAL_VOLUME")
        if rel_strength:
            signals.append("RELATIVE_STRENGTH")
        if trend_reversal:
            signals.append("TREND_REVERSAL")
        if bullish_momentum or bearish_momentum:
            signals.append("MOMENTUM")
        if volatility_expansion:
            signals.append("VOLATILITY_EXPANSION")
        if sector_rotation_active and (bullish_breakout or bullish_momentum or rel_strength):
            signals.append("SECTOR_ROTATION")

        has_fno = bool(instrument_meta.get("has_fno")) if instrument_meta else False
        if has_fno and (bullish_breakout or bearish_breakout or bullish_momentum or bearish_momentum or unusual_volume):
            signals.append("FNO_OPPORTUNITY")

        if not (bullish_breakout or bearish_breakout or bullish_momentum or bearish_momentum or bullish_reversal or bearish_reversal or (unusual_volume and volatility_expansion)):
            return None

        bullish_bias = bullish_breakout or bullish_momentum or bullish_reversal or (not bearish_breakout and not bearish_momentum and not bearish_reversal and e9 >= e21)
        if bullish_bias:
            direction = "BUY"
            breakout_type = (
                "20_BAR_HIGH_BREAKOUT"
                if bullish_breakout
                else ("EMA_BULLISH_REVERSAL" if bullish_reversal else "VOLUME_MOMENTUM_SURGE")
            )
            sl = round(ltp - 1.25 * a14, 2)
            risk_unit = max(0.05, ltp - sl)
            target_1 = round(ltp + 2.0 * risk_unit, 2)
            target_2 = round(ltp + 3.0 * risk_unit, 2)
        else:
            direction = "SELL"
            breakout_type = (
                "20_BAR_LOW_BREAKDOWN"
                if bearish_breakout
                else ("EMA_BEARISH_REVERSAL" if bearish_reversal else "BEARISH_VOLUME_SURGE")
            )
            sl = round(ltp + 1.25 * a14, 2)
            risk_unit = max(0.05, sl - ltp)
            target_1 = round(ltp - 2.0 * risk_unit, 2)
            target_2 = round(ltp - 3.0 * risk_unit, 2)

        score = 62.0
        if bullish_breakout or bearish_breakout:
            score += 14.0
        if rvol >= 2.0:
            score += 12.0
        elif rvol >= eff_min_rvol:
            score += 7.0
        if (direction == "BUY" and r14 >= 60.0) or (direction == "SELL" and r14 <= 40.0):
            score += 6.0
        if rel_strength:
            score += 4.0
        if trend_reversal:
            score += 4.0
        if volatility_expansion:
            score += 3.0
        if sector_rotation_active:
            score += 3.0
        score = round(min(98.0, score), 2)
        if score < self.min_score:
            return None

        reasoning = (
            f"{breakout_type} | Signals={','.join(signals)} | LTP={ltp:.2f}, VWAP={vwap_val:.2f}, "
            f"EMA9={e9:.2f}/EMA21={e21:.2f}, RSI14={r14:.1f}, RVOL={rvol:.2f}x"
        )
        return {
            "alert_id": f"SCAN-{symbol.upper()}-{now.strftime('%Y%m%d%H%M')}",
            "agent_name": self.AGENT_NAME,
            "symbol": symbol.upper(),
            "exchange": (instrument_meta or {}).get("exchange", "NSE"),
            "instrument_type": (instrument_meta or {}).get("instrument_type", "EQUITY"),
            "sector": (instrument_meta or {}).get("sector"),
            "market_cap_tier": (instrument_meta or {}).get("market_cap_tier", "UNKNOWN"),
            "has_fno": has_fno,
            "direction": direction,
            "timeframe": "15m",
            "breakout_type": breakout_type,
            "signals": signals,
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
            "volume": int(quote.volume or curr_vol),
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
        instruments_by_symbol: Optional[Dict[str, Dict[str, Any]]] = None,
        benchmark_return_pct: Optional[float] = None,
        filters: Optional[ScannerFilter] = None,
    ) -> List[Dict[str, Any]]:
        alerts: List[Dict[str, Any]] = []
        sector_bull_counts: Dict[str, int] = {}
        sector_total_counts: Dict[str, int] = {}

        # Precompute sector breadth when sector metadata is available
        if instruments_by_symbol:
            for sym, q in quotes.items():
                meta = instruments_by_symbol.get(sym.upper())
                sec = (meta or {}).get("sector")
                if not sec or q.status not in (DataStatus.LIVE, DataStatus.DELAYED):
                    continue
                hist = candles_by_symbol.get(sym.upper()) or candles_by_symbol.get(sym)
                c_list = (hist or {}).get("candles") or []
                if len(c_list) >= 2:
                    sector_total_counts[sec] = sector_total_counts.get(sec, 0) + 1
                    if float(c_list[-1]["close"]) > float(c_list[0]["close"]):
                        sector_bull_counts[sec] = sector_bull_counts.get(sec, 0) + 1

        hot_sectors: Set[str] = {
            sec for sec, tot in sector_total_counts.items()
            if tot >= 2 and (sector_bull_counts.get(sec, 0) / tot) >= 0.65
        }

        desired_signals = {s.upper() for s in (filters.signal_types or [])} if (filters and filters.signal_types) else None

        for sym, q in quotes.items():
            sym_u = sym.upper()
            if sym_u in INDEX_EXCLUSIONS:
                continue
            meta = (instruments_by_symbol or {}).get(sym_u)
            if filters:
                if filters.exchange and meta and meta.get("exchange") != filters.exchange.upper():
                    continue
                if filters.instrument_type and meta and meta.get("instrument_type") != filters.instrument_type.upper():
                    continue
                if filters.sector and (not meta or (meta.get("sector") or "").lower() != filters.sector.lower()):
                    continue
                if filters.market_cap_tier and (not meta or (meta.get("market_cap_tier") or "").upper() != filters.market_cap_tier.upper()):
                    continue
                if filters.has_fno_only and (not meta or not meta.get("has_fno")):
                    continue
                if filters.min_price is not None and q.ltp < filters.min_price:
                    continue
                if filters.max_price is not None and q.ltp > filters.max_price:
                    continue
                if filters.min_volume is not None and int(q.volume or 0) < filters.min_volume:
                    continue

            hist = candles_by_symbol.get(sym_u) or candles_by_symbol.get(sym)
            if not hist:
                continue
            sec_name = (meta or {}).get("sector")
            alert = self.scan_symbol(
                symbol=sym_u,
                quote=q,
                candles=hist.get("candles") or [],
                data_status=hist.get("data_status") or "UNAVAILABLE",
                now_ist=now_ist,
                instrument_meta=meta,
                benchmark_return_pct=benchmark_return_pct,
                sector_rotation_active=bool(sec_name and sec_name in hot_sectors),
                min_rvol_override=filters.min_rvol if filters else None,
            )
            if alert:
                if desired_signals and not (desired_signals & set(alert["signals"])):
                    continue
                alerts.append(alert)

        alerts.sort(key=lambda a: a["quality_score"], reverse=True)
        return alerts

    def scan_full_market(
        self,
        failover: Any,
        instrument_master: Optional[Any],
        filters: Optional[ScannerFilter] = None,
        max_candle_fetches: int = 40,
        now_ist: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Two-stage full-market scanner with batching, liquidity prioritisation, and pagination."""
        flt = filters or ScannerFilter()
        inst_map: Dict[str, Dict[str, Any]] = {}
        symbols: List[str] = []

        if instrument_master is not None and instrument_master.has_instruments():
            itype_list = [flt.instrument_type.upper()] if flt.instrument_type else ["EQUITY", "ETF"]
            rows = instrument_master.get_scan_universe(
                exchange=flt.exchange,
                instrument_types=itype_list,
                sector=flt.sector,
                market_cap_tier=flt.market_cap_tier,
                has_fno_only=flt.has_fno_only,
            )
            for r in rows:
                sym = r["trading_symbol"].upper()
                if sym in INDEX_EXCLUSIONS:
                    continue
                if sym not in inst_map:
                    inst_map[sym] = r
                    symbols.append(sym)
        else:
            symbols = []

        total_universe = len(symbols)
        if total_universe == 0:
            return {
                "total_universe": 0,
                "candidates_evaluated": 0,
                "total_alerts": 0,
                "page": flt.page,
                "page_size": flt.page_size,
                "alerts": [],
            }

        # Stage 1: Batch quotes across universe (allow_demo_preview=False so no fake sample alerts)
        quotes = failover.get_quotes_batch(symbols, allow_demo_preview=False, batch_size=50)

        # Filter to verified LIVE/DELAYED quotes + price/volume liquidity gates & rank by turnover
        liquid_candidates: List[tuple[float, str]] = []
        for sym in symbols:
            q = quotes.get(sym)
            if not q or q.status not in (DataStatus.LIVE, DataStatus.DELAYED) or q.ltp <= 0:
                continue
            if flt.min_price is not None and q.ltp < flt.min_price:
                continue
            if flt.max_price is not None and q.ltp > flt.max_price:
                continue
            if flt.min_volume is not None and int(q.volume or 0) < flt.min_volume:
                continue
            turnover = float(q.ltp) * max(1, int(q.volume or 1))
            # Slightly prioritize F&O-eligible liquid stocks when turnover is tied
            priority = turnover * (1.25 if inst_map.get(sym, {}).get("has_fno") else 1.0)
            liquid_candidates.append((priority, sym))

        liquid_candidates.sort(key=lambda x: x[0], reverse=True)
        prioritized_syms = [sym for _, sym in liquid_candidates[:max(1, max_candle_fetches)]]

        # Benchmark return for Relative Strength
        benchmark_ret: Optional[float] = None
        bench_hist = failover.get_historical_candles("NIFTY", interval="15m", days=10, allow_demo_preview=False)
        if bench_hist.get("data_status") in ("LIVE", "DELAYED"):
            bc = bench_hist.get("candles") or []
            if len(bc) >= 20 and float(bc[-20]["close"]) > 0:
                benchmark_ret = ((float(bc[-1]["close"]) - float(bc[-20]["close"])) / float(bc[-20]["close"])) * 100.0

        # Stage 2: Fetch candles for prioritized liquid candidates
        candles_map: Dict[str, Dict[str, Any]] = {}
        for sym in prioritized_syms:
            hist = failover.get_historical_candles(sym, interval="15m", days=10, allow_demo_preview=False)
            if hist.get("data_status") in ("LIVE", "DELAYED"):
                candles_map[sym] = hist

        prioritized_quotes = {s: quotes[s] for s in prioritized_syms if s in quotes}
        all_alerts = self.scan_universe(
            quotes=prioritized_quotes,
            candles_by_symbol=candles_map,
            now_ist=now_ist,
            instruments_by_symbol=inst_map,
            benchmark_return_pct=benchmark_ret,
            filters=flt,
        )

        total_alerts = len(all_alerts)
        page = max(1, int(flt.page))
        page_size = max(1, min(200, int(flt.page_size)))
        paged_alerts = all_alerts[(page - 1) * page_size : page * page_size]

        return {
            "total_universe": total_universe,
            "candidates_evaluated": len(prioritized_syms),
            "total_alerts": total_alerts,
            "page": page,
            "page_size": page_size,
            "alerts": paged_alerts,
        }
