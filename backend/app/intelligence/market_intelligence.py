"""Market Intelligence Engine for StockYari V5.

Provides evidence-backed analysis across:
- FII/DII institutional flow
- India VIX & volatility regime
- Market breadth & sector strength
- Order-flow & bid/ask imbalance
- Volume expansion & unusual activity
- Price & Open Interest (OI) buildup
- Company news & market catalysts
- Breakout / breakdown confirmation
- Options chain intelligence & Greeks
- Multi-factor market regime detection

Strict data-honesty rule:
Never fabricate live data. If a feed (e.g. FII/DII, market depth, news) is unavailable or
only DEMO_SAMPLE, explicitly report its status, source, timestamp, and confidence=0 where applicable.
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.models.schemas import DataStatus, MarketDataRecord, MarketRegime
from app.strategies.indicators import atr, ema, rsi, vwap
from app.strategies.options import analyze_option_chain, black_scholes_greeks, classify_buildup

IST = ZoneInfo("Asia/Kolkata")

SECTOR_INDEX_MAP: Dict[str, str] = {
    "NIFTY BANK": "NIFTY BANK",
    "NIFTY IT": "NIFTY IT",
    "NIFTY AUTO": "NIFTY AUTO",
    "NIFTY PHARMA": "NIFTY PHARMA",
    "NIFTY FMCG": "NIFTY FMCG",
    "NIFTY METAL": "NIFTY METAL",
    "NIFTY ENERGY": "NIFTY ENERGY",
    "NIFTY PSU BANK": "NIFTY PSU BANK",
    "NIFTY REALTY": "NIFTY REALTY",
}

# Broker instrument files carry no sector data. The per-sector position limit covers the companies listed here.
_SECTOR_COMPANIES: Dict[str, str] = {
    "NIFTY BANK": "HDFCBANK ICICIBANK AXISBANK KOTAKBANK INDUSINDBK FEDERALBNK IDFCFIRSTB AUBANK BANDHANBNK YESBANK RBLBANK",
    "NIFTY PSU BANK": "SBIN BANKBARODA PNB CANBK UNIONBANK INDIANB BANKINDIA",
    "NIFTY IT": "TCS INFY HCLTECH WIPRO TECHM LTIM PERSISTENT COFORGE MPHASIS OFSS",
    "NIFTY AUTO": "TMPV TMCV TATAMOTORS MARUTI M&M BAJAJ-AUTO EICHERMOT HEROMOTOCO TVSMOTOR ASHOKLEY BHARATFORG MOTHERSON BOSCHLTD",
    "NIFTY PHARMA": "SUNPHARMA CIPLA DRREDDY DIVISLAB LUPIN AUROPHARMA TORNTPHARM ZYDUSLIFE ALKEM BIOCON GLENMARK",
    "NIFTY FMCG": "ITC HINDUNILVR NESTLEIND BRITANNIA TATACONSUM DABUR MARICO GODREJCP COLPAL VBL TRENT",
    "NIFTY METAL": "TATASTEEL JSWSTEEL HINDALCO VEDL SAIL NMDC JINDALSTEL NATIONALUM HINDZINC",
    "NIFTY ENERGY": "RELIANCE NTPC ONGC POWERGRID COALINDIA BPCL IOC HINDPETRO GAIL TATAPOWER ADANIGREEN JSWENERGY",
    "NIFTY REALTY": "DLF GODREJPROP LODHA OBEROIRLTY PRESTIGE PHOENIXLTD",
}
SECTOR_MAP: Dict[str, str] = {
    company: sector for sector, companies in _SECTOR_COMPANIES.items() for company in companies.split()
}


class MarketIntelligenceEngine:
    """Computes structured, evidence-backed Indian market intelligence."""

    def __init__(self) -> None:
        self._fii_dii_snapshot: Optional[Dict[str, Any]] = None
        self._news_catalysts: Dict[str, List[Dict[str, Any]]] = {}

    def set_fii_dii_snapshot(
        self,
        fii_net_cr: float,
        dii_net_cr: float,
        trade_date: str,
        source: str = "NSE_FII_DII_INGEST",
        timestamp: Optional[str] = None,
    ) -> Dict[str, Any]:
        ts = timestamp or datetime.now(IST).isoformat()
        self._fii_dii_snapshot = {
            "fii_net_cr": round(float(fii_net_cr), 2),
            "dii_net_cr": round(float(dii_net_cr), 2),
            "trade_date": trade_date,
            "source": source,
            "timestamp": ts,
        }
        return self.analyze_fii_dii()

    def set_news_catalysts(self, symbol: str, items: List[Dict[str, Any]]) -> None:
        self._news_catalysts[symbol.upper()] = items

    def analyze_fii_dii(self, now_ist: Optional[datetime] = None) -> Dict[str, Any]:
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        if not self._fii_dii_snapshot:
            return {
                "status": "UNAVAILABLE",
                "fii_net_cr": None,
                "dii_net_cr": None,
                "combined_net_cr": None,
                "bias": "UNKNOWN",
                "confidence": 0,
                "source": "NONE",
                "timestamp": now.isoformat(),
                "evidence": [
                    "Live FII/DII institutional flow feed is not configured or has not been ingested for today."
                ],
                "summary": "FII/DII institutional flow unavailable; regime relies on price, VIX, and breadth.",
            }

        snap = self._fii_dii_snapshot
        fii = float(snap["fii_net_cr"])
        dii = float(snap["dii_net_cr"])
        net = round(fii + dii, 2)
        if net >= 1000:
            bias = "INSTITUTIONAL_ACCUMULATION"
            conf = 82
        elif net <= -1000:
            bias = "INSTITUTIONAL_DISTRIBUTION"
            conf = 82
        elif fii < -500 and dii > 500:
            bias = "FII_SELL_DII_ABSORPTION"
            conf = 68
        elif fii > 500 and dii < -500:
            bias = "FII_BUY_DII_PROFIT_BOOKING"
            conf = 68
        else:
            bias = "BALANCED_FLOW"
            conf = 60

        return {
            "status": "LIVE",
            "fii_net_cr": fii,
            "dii_net_cr": dii,
            "combined_net_cr": net,
            "trade_date": snap["trade_date"],
            "bias": bias,
            "confidence": conf,
            "source": snap["source"],
            "timestamp": snap["timestamp"],
            "evidence": [
                f"FII Net Cash: ₹{fii:+.2f} Cr ({snap['trade_date']})",
                f"DII Net Cash: ₹{dii:+.2f} Cr",
                f"Combined Institutional Net: ₹{net:+.2f} Cr → {bias}",
            ],
            "summary": f"FII ₹{fii:+.0f} Cr & DII ₹{dii:+.0f} Cr (net ₹{net:+.0f} Cr) indicate {bias.replace('_', ' ').lower()}.",
        }

    def analyze_india_vix(self, vix_quote: Optional[MarketDataRecord], now_ist: Optional[datetime] = None) -> Dict[str, Any]:
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        if not vix_quote or vix_quote.ltp <= 0:
            return {
                "status": "UNAVAILABLE",
                "vix": None,
                "regime": "UNKNOWN",
                "confidence": 0,
                "source": "NONE",
                "timestamp": now.isoformat(),
                "evidence": ["India VIX quote unavailable; autonomous entries must remain blocked."],
                "impact": "Cannot size volatility-adjusted stops or authorize autonomous entries without live VIX.",
            }

        vix = round(float(vix_quote.ltp), 2)
        is_live = vix_quote.status in (DataStatus.LIVE, DataStatus.DELAYED)
        status_str = "DEMO_SAMPLE" if vix_quote.status == DataStatus.SAMPLE else vix_quote.status.value

        if vix < 13.0:
            vix_regime = "CALM_LOW_VOL"
            impact = "Low implied volatility favors trend-following breakouts and debit spreads; option selling yields are compressed."
        elif vix <= 17.5:
            vix_regime = "NORMAL_BALANCED"
            impact = "Normal volatility supports standard ATR stops, ORB momentum, and defined-risk vertical spreads."
        elif vix <= 22.0:
            vix_regime = "ELEVATED_CAUTION"
            impact = "Elevated volatility widens intraday swings; prefer tighter position sizing and defined-risk spreads."
        else:
            vix_regime = "HIGH_VOLATILITY_STRESS"
            impact = "VIX > 22 signals high fear/whipsaw risk; reduce exposure, widen ATR buffers, and avoid naked directional risk."

        return {
            "status": status_str,
            "vix": vix,
            "regime": vix_regime,
            "is_live": is_live,
            "confidence": 90 if is_live else 25,
            "source": vix_quote.source,
            "timestamp": vix_quote.exchange_timestamp.isoformat(),
            "evidence": [
                f"INDIAVIX = {vix:.2f} ({status_str}, source={vix_quote.source})",
                f"Volatility band: {vix_regime}",
            ],
            "impact": impact,
        }

    def analyze_breadth_and_sectors(
        self,
        quotes: Dict[str, MarketDataRecord],
        candles_map: Dict[str, Dict[str, Any]],
        now_ist: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        advances = 0
        declines = 0
        unchanged = 0
        above_ema20 = 0
        above_ema21 = 0
        above_ema50 = 0
        evaluated = 0
        sector_buckets: Dict[str, List[float]] = {}
        sector_indices_data: Dict[str, Dict[str, Any]] = {}
        sources_seen: set[str] = set()
        live_count = 0

        for sym, q in quotes.items():
            u = sym.upper()
            if u in ("NIFTY", "BANKNIFTY", "INDIAVIX") or q.ltp <= 0:
                continue
            hist = candles_map.get(u) or {}
            candles = hist.get("candles") or []
            if len(candles) < 2:
                if u in SECTOR_INDEX_MAP:
                    sector_indices_data[u] = {
                        "sector": u,
                        "ltp": round(q.ltp, 2),
                        "change_pct": 0.0,
                        "status": "DEMO_SAMPLE" if q.status == DataStatus.SAMPLE else q.status.value,
                    }
                continue
            ref_open = float(candles[0].get("open") or candles[0].get("close") or q.ltp)
            chg_pct = ((q.ltp - ref_open) / ref_open * 100.0) if ref_open > 0 else 0.0

            if u in SECTOR_INDEX_MAP:
                sector_indices_data[u] = {
                    "sector": u,
                    "ltp": round(q.ltp, 2),
                    "change_pct": round(chg_pct, 2),
                    "status": "DEMO_SAMPLE" if q.status == DataStatus.SAMPLE else q.status.value,
                }
                sector_buckets.setdefault(u, []).append(chg_pct)
                continue

            evaluated += 1
            sources_seen.add(q.source)
            if q.status in (DataStatus.LIVE, DataStatus.DELAYED):
                live_count += 1
            if chg_pct > 0.1:
                advances += 1
            elif chg_pct < -0.1:
                declines += 1
            else:
                unchanged += 1

            closes = [float(c["close"]) for c in candles]
            if len(closes) >= 20 and q.ltp >= ema(closes, 20):
                above_ema20 += 1
            if len(closes) >= 21 and q.ltp >= ema(closes, 21):
                above_ema21 += 1
            if len(closes) >= 50 and q.ltp >= ema(closes, 50):
                above_ema50 += 1

            sec = SECTOR_MAP.get(u, "Broad Market")
            sector_buckets.setdefault(sec, []).append(chg_pct)

        ad_ratio = round(advances / max(1, declines), 2) if evaluated > 0 else 0.0
        pct_above_ema20 = round((above_ema20 / evaluated) * 100.0, 1) if evaluated > 0 else 0.0
        pct_above_ema21 = round((above_ema21 / evaluated) * 100.0, 1) if evaluated > 0 else 0.0
        pct_above_ema50 = round((above_ema50 / evaluated) * 100.0, 1) if evaluated > 0 else 0.0
        sectors = [
            {
                "sector": sec,
                "avg_change_pct": round(sum(vals) / len(vals), 2),
                "constituents": len(vals),
                "strength": "LEADING" if (sum(vals) / len(vals)) >= 0.35 else ("LAGGING" if (sum(vals) / len(vals)) <= -0.35 else "NEUTRAL"),
            }
            for sec, vals in sector_buckets.items()
        ]
        sectors.sort(key=lambda s: s["avg_change_pct"], reverse=True)

        data_status = "LIVE" if (evaluated > 0 and live_count == evaluated) else ("DELAYED" if live_count > 0 else "DEMO_SAMPLE")
        conf = 85 if live_count == evaluated and evaluated >= 4 else (55 if live_count > 0 else 25)
        if evaluated == 0:
            data_status = "UNAVAILABLE"
            conf = 0

        vix_q = quotes.get("INDIAVIX")
        vix_val = vix_q.ltp if (vix_q and vix_q.ltp > 0) else None
        if vix_val and vix_val > 22.0:
            broad_regime = "HIGH_VOLATILITY"
        elif ad_ratio >= 1.3 and pct_above_ema20 >= 60.0:
            broad_regime = "TRENDING_BULLISH"
        elif ad_ratio <= 0.75 and pct_above_ema20 <= 40.0:
            broad_regime = "TRENDING_BEARISH"
        else:
            broad_regime = "RANGE_BOUND"

        return {
            "status": data_status,
            "advances": advances,
            "declines": declines,
            "unchanged": unchanged,
            "evaluated": evaluated,
            "ad_ratio": ad_ratio,
            "pct_above_ema20": pct_above_ema20,
            "pct_above_ema21": pct_above_ema21,
            "pct_above_ema50": pct_above_ema50,
            "market_regime": broad_regime,
            "sectors": sectors,
            "sector_indices": list(sector_indices_data.values()),
            "confidence": conf,
            "source": ", ".join(sorted(sources_seen)) if sources_seen else "NONE",
            "timestamp": now.isoformat(),
            "evidence": [
                f"Universe Breadth: {advances} Advances / {declines} Declines / {unchanged} Flat (A/D {ad_ratio})",
                f"Trend Participation: {pct_above_ema20}% above EMA20 · {pct_above_ema50}% above EMA50 ({broad_regime})",
            ],
        }

    def analyze_symbol_microstructure(
        self,
        symbol: str,
        quote: Optional[MarketDataRecord],
        candles: List[Dict[str, Any]],
        data_status: str = "DEMO_SAMPLE",
        now_ist: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Analyzes order-flow, volume expansion, breakout confirmation, and catalyst status for a symbol."""
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        sym = symbol.upper()
        if not quote or quote.ltp <= 0 or not candles:
            return {
                "symbol": sym,
                "status": "UNAVAILABLE",
                "confidence": 0,
                "source": "NONE",
                "timestamp": now.isoformat(),
                "evidence": [f"Insufficient quote or candle history for {sym}."],
            }

        closes = [float(c["close"]) for c in candles]
        highs = [float(c["high"]) for c in candles]
        lows = [float(c["low"]) for c in candles]
        vols = [max(0.0, float(c.get("volume") or 0.0)) for c in candles]
        ltp = float(quote.ltp)

        # 1. Level-2 Order-flow & Market Depth
        bid_px = float(quote.bid) if quote.bid is not None else 0.0
        ask_px = float(quote.ask) if quote.ask is not None else 0.0
        has_depth = bid_px > 0 and ask_px > 0
        spread_pct = round(((ask_px - bid_px) / ltp) * 100.0, 4) if has_depth else None
        mid_px = (bid_px + ask_px) / 2.0 if has_depth else None
        last_high, last_low, last_close = highs[-1], lows[-1], closes[-1]
        bar_range = max(0.01, last_high - last_low)
        clv = round(((last_close - last_low) - (last_high - last_close)) / bar_range, 3)  # -1..+1

        depth_bids = getattr(quote, "depth_bids", []) or []
        depth_asks = getattr(quote, "depth_asks", []) or []
        top5_bid_qty = sum(int(b.get("qty") or 0) for b in depth_bids[:5]) or int(getattr(quote, "bid_qty", 0) or 0)
        top5_ask_qty = sum(int(a.get("qty") or 0) for a in depth_asks[:5]) or int(getattr(quote, "ask_qty", 0) or 0)
        bid_ask_imbalance_ratio = (
            round(top5_bid_qty / max(1, top5_ask_qty), 2)
            if (top5_bid_qty > 0 or top5_ask_qty > 0)
            else None
        )

        # Cumulative delta approximation over last 10 candles
        cum_delta = 0.0
        for c in candles[-10:]:
            ch = float(c.get("high") or c["close"])
            cl = float(c.get("low") or c["close"])
            cc = float(c["close"])
            cv = float(c.get("volume") or 0.0)
            rng = max(0.01, ch - cl)
            c_clv = ((cc - cl) - (ch - cc)) / rng
            cum_delta += c_clv * cv
        cum_delta = round(cum_delta, 1)

        if bid_ask_imbalance_ratio is not None:
            if bid_ask_imbalance_ratio >= 1.4 and clv > 0.15:
                book_pressure = "AGGRESSIVE_BUYING"
            elif bid_ask_imbalance_ratio <= 0.7 and clv < -0.15:
                book_pressure = "AGGRESSIVE_SELLING"
            elif bid_ask_imbalance_ratio >= 1.3:
                book_pressure = "BUYER_ABSORPTION"
            elif bid_ask_imbalance_ratio <= 0.75:
                book_pressure = "SELLER_ABSORPTION"
            else:
                book_pressure = "BALANCED"
        elif has_depth and mid_px:
            if ltp >= ask_px:
                book_pressure = "AGGRESSIVE_BUYING"
            elif ltp <= bid_px:
                book_pressure = "AGGRESSIVE_SELLING"
            else:
                book_pressure = "BALANCED"
        else:
            book_pressure = "AGGRESSIVE_BUYING" if clv > 0.35 else ("AGGRESSIVE_SELLING" if clv < -0.35 else "BALANCED")

        # 2. Volume Expansion & Unusual Activity
        lookback = vols[-21:-1] if len(vols) >= 21 else vols[:-1]
        avg_vol = (sum(lookback) / len(lookback)) if lookback else (vols[-1] or 1.0)
        curr_vol = vols[-1]
        rvol = round(curr_vol / avg_vol, 2) if avg_vol > 0 else 1.0
        mean_v = avg_vol
        std_v = math.sqrt(sum((v - mean_v) ** 2 for v in lookback) / max(1, len(lookback))) if lookback else 0.0
        vol_zscore = round((curr_vol - mean_v) / std_v, 2) if std_v > 0 else 0.0
        price_chg_pct = round(((closes[-1] - closes[-2]) / closes[-2]) * 100.0, 2) if len(closes) >= 2 and closes[-2] > 0 else 0.0
        if rvol >= 1.5 and abs(price_chg_pct) >= 0.25:
            vol_confirmation = "CONFIRMED_EXPANSION"
        elif rvol >= 1.8 and abs(price_chg_pct) < 0.15:
            vol_confirmation = "CHURN_ABSORPTION"
        elif rvol < 0.8:
            vol_confirmation = "LOW_VOLUME_DRIFT"
        else:
            vol_confirmation = "NORMAL_PARTICIPATION"

        # 3. Breakout / Breakdown Confirmation
        e9 = round(ema(closes, 9), 2)
        e20 = round(ema(closes, 20), 2)
        e21 = round(ema(closes, 21), 2)
        e50 = round(ema(closes, 50), 2)
        r14 = round(rsi(closes, 14), 2) if len(closes) >= 15 else 50.0
        a14 = round(atr(highs, lows, closes, 14), 2) if len(closes) >= 15 else round(ltp * 0.005, 2)
        vwap_val = round(vwap(closes[-20:], [int(v) for v in vols[-20:]]), 2)
        vwap_dev_pct = round(((ltp - vwap_val) / vwap_val) * 100.0, 2) if vwap_val > 0 else 0.0
        prior_high = max(highs[-21:-1]) if len(highs) >= 21 else max(highs[:-1] or [ltp])
        prior_low = min(lows[-21:-1]) if len(lows) >= 21 else min(lows[:-1] or [ltp])

        if ltp > prior_high and e9 > e21 and ltp >= vwap_val and rvol >= 1.3:
            breakout_state = "CONFIRMED_BREAKOUT"
        elif ltp < prior_low and e9 < e21 and ltp <= vwap_val and rvol >= 1.3:
            breakout_state = "CONFIRMED_BREAKDOWN"
        elif e9 > e21 and ltp > vwap_val:
            breakout_state = "BULLISH_TREND_CONTINUATION"
        elif e9 < e21 and ltp < vwap_val:
            breakout_state = "BEARISH_TREND_CONTINUATION"
        else:
            breakout_state = "CONSOLIDATION"

        # 4. News / Catalyst status (honest)
        news_items = self._news_catalysts.get(sym, [])
        news_section = (
            {
                "status": "LIVE",
                "catalyst_risk": "ELEVATED" if len(news_items) > 0 else "LOW",
                "items": news_items[:5],
            }
            if news_items
            else {
                "status": "UNAVAILABLE",
                "catalyst_risk": "UNVERIFIED",
                "items": [],
                "note": "No live corporate-announcement or news feed configured for this symbol.",
            }
        )

        is_live = quote.status in (DataStatus.LIVE, DataStatus.DELAYED) and str(data_status).upper() in ("LIVE", "DELAYED")
        conf = 82 if (is_live and breakout_state.startswith("CONFIRMED")) else (68 if is_live else 30)

        evidence = [
            f"Price ₹{ltp:.2f} ({price_chg_pct:+.2f}%) vs VWAP ₹{vwap_val:.2f}, EMA9 ₹{e9:.2f} / EMA21 ₹{e21:.2f}, RSI14={r14}",
            f"Volume: {int(curr_vol)} vs 20-bar avg {int(avg_vol)} (RVOL {rvol}x, Z={vol_zscore}) → {vol_confirmation}",
            f"Order-Flow: {book_pressure} (CLV={clv:+.2f}" + (f", Spread={spread_pct:.3f}%)" if spread_pct is not None else ", L2 depth unavailable)"),
            f"Structure: {breakout_state} (20-bar range ₹{prior_low:.2f}–₹{prior_high:.2f})",
        ]

        return {
            "symbol": sym,
            "status": "DEMO_SAMPLE" if quote.status == DataStatus.SAMPLE else quote.status.value,
            "source": quote.source,
            "timestamp": quote.exchange_timestamp.isoformat(),
            "confidence": conf,
            "ltp": round(ltp, 2),
            "price_change_pct": price_chg_pct,
            "indicators": {
                "ema_9": e9,
                "ema_20": e20,
                "ema_21": e21,
                "ema_50": e50,
                "rsi_14": r14,
                "atr_14": a14,
                "vwap": vwap_val,
                "vwap_deviation_pct": vwap_dev_pct,
                "prior_20_high": round(prior_high, 2),
                "prior_20_low": round(prior_low, 2),
            },
            "order_flow": {
                "depth_available": has_depth,
                "bid": quote.bid,
                "ask": quote.ask,
                "top5_bid_qty": top5_bid_qty,
                "top5_ask_qty": top5_ask_qty,
                "bid_ask_imbalance_ratio": bid_ask_imbalance_ratio,
                "vwap": vwap_val,
                "vwap_deviation_pct": vwap_dev_pct,
                "cumulative_delta": cum_delta,
                "spread_pct": spread_pct,
                "candle_clv": clv,
                "pressure": book_pressure,
            },
            "volume_analysis": {
                "current_volume": int(curr_vol),
                "avg_20_volume": int(avg_vol),
                "rvol": rvol,
                "z_score": vol_zscore,
                "unusual_activity": rvol >= 1.8 or vol_zscore >= 2.0,
                "confirmation": vol_confirmation,
            },
            "breakout": {
                "state": breakout_state,
                "confirmed": breakout_state in ("CONFIRMED_BREAKOUT", "CONFIRMED_BREAKDOWN"),
            },
            "catalysts": news_section,
            "evidence": evidence,
        }

    def analyze_options_intelligence(
        self,
        symbol: str,
        raw_chain: Dict[str, Any],
        vix_val: Optional[float] = None,
        now_ist: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        chain = raw_chain.get("chain") or []
        data_status = str(raw_chain.get("data_status") or "UNAVAILABLE")
        provider = str(raw_chain.get("provider") or "NONE")
        if not chain:
            return {
                "symbol": symbol.upper(),
                "status": "UNAVAILABLE",
                "favorable": False,
                "confidence": 0,
                "source": provider,
                "timestamp": now.isoformat(),
                "evidence": ["Option chain unavailable."],
            }

        analytics = analyze_option_chain(chain)
        spot = float(raw_chain.get("spot") or chain[len(chain) // 2]["strike"])
        atm = min(chain, key=lambda r: abs(float(r["strike"]) - spot))
        atm_iv = float(atm.get("ce_iv") or 14.0)
        greeks_ce = black_scholes_greeks(spot, float(atm["strike"]), 7 / 365.0, 0.07, max(0.05, atm_iv / 100.0), "CE")
        greeks_pe = black_scholes_greeks(spot, float(atm["strike"]), 7 / 365.0, 0.07, max(0.05, float(atm.get("pe_iv") or atm_iv) / 100.0), "PE")

        pcr_oi = float(analytics["pcr_oi"])
        buildup_hint = classify_buildup(1.0 if pcr_oi >= 1.05 else -1.0, 1.0 if pcr_oi >= 0.9 else -1.0)
        iv_skew = round(float(atm.get("pe_iv") or atm_iv) - atm_iv, 2)
        favorable = data_status in ("LIVE", "DELAYED") and (vix_val is None or vix_val <= 22.0) and atm_iv <= 28.0
        setup_bias = "BULL_CALL_SPREAD" if pcr_oi >= 1.05 else ("BEAR_PUT_SPREAD" if pcr_oi <= 0.85 else "IRON_CONDOR_NEUTRAL")

        return {
            "symbol": symbol.upper(),
            "status": data_status,
            "source": provider,
            "timestamp": now.isoformat(),
            "confidence": 82 if data_status in ("LIVE", "DELAYED") else 25,
            "spot": round(spot, 2),
            "atm_strike": atm["strike"],
            "atm_iv": atm_iv,
            "iv_skew_pe_minus_ce": iv_skew,
            "analytics": analytics,
            "atm_ce_greeks": greeks_ce,
            "atm_pe_greeks": greeks_pe,
            "oi_interpretation": buildup_hint,
            "recommended_structure": setup_bias,
            "favorable": favorable,
            "evidence": [
                f"PCR(OI)={pcr_oi} & PCR(Vol)={analytics['pcr_vol']} | Max Pain={analytics['max_pain']}",
                f"OI Walls: Resistance {analytics['call_wall']} CE / Support {analytics['put_wall']} PE",
                f"ATM {atm['strike']} IV={atm_iv}% (Skew {iv_skew:+.2f}%) | CE Delta {greeks_ce['delta']}, Theta {greeks_ce['theta']}",
            ],
        }

    def build_overview(
        self,
        quotes: Dict[str, MarketDataRecord],
        candles_map: Dict[str, Dict[str, Any]],
        nifty_change_pct: float,
        option_chain_raw: Optional[Dict[str, Any]] = None,
        now_ist: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        vix_q = quotes.get("INDIAVIX")
        vix_intel = self.analyze_india_vix(vix_q, now)
        fii_dii = self.analyze_fii_dii(now)
        breadth = self.analyze_breadth_and_sectors(quotes, candles_map, now)
        options_intel = (
            self.analyze_options_intelligence("NIFTY", option_chain_raw, vix_intel.get("vix"), now)
            if option_chain_raw
            else None
        )

        # Multi-factor Market Regime Synthesis
        vix_val = vix_intel.get("vix")
        vix_live = bool(vix_intel.get("is_live"))
        ad_ratio = breadth.get("ad_ratio", 1.0)

        if not vix_live:
            regime = MarketRegime.UNCERTAIN.value
            regime_conf = 25
            regime_reason = "Live India VIX unavailable; regime cannot authorize autonomous entries."
        elif vix_val and vix_val > 22.0:
            regime = MarketRegime.HIGH_VOLATILITY.value
            regime_conf = 88
            regime_reason = f"India VIX elevated at {vix_val}; high volatility regime."
        elif nifty_change_pct >= 0.7 and ad_ratio >= 1.3:
            regime = MarketRegime.STRONG_BULLISH.value
            regime_conf = 86
            regime_reason = f"Nifty {nifty_change_pct:+.2f}% with strong breadth A/D {ad_ratio}."
        elif nifty_change_pct >= 0.2:
            regime = MarketRegime.WEAK_BULLISH.value
            regime_conf = 72
            regime_reason = f"Nifty {nifty_change_pct:+.2f}% mild bullish drift (A/D {ad_ratio})."
        elif nifty_change_pct <= -0.7 and ad_ratio <= 0.75:
            regime = MarketRegime.STRONG_BEARISH.value
            regime_conf = 86
            regime_reason = f"Nifty {nifty_change_pct:+.2f}% with weak breadth A/D {ad_ratio}."
        elif nifty_change_pct <= -0.2:
            regime = MarketRegime.WEAK_BEARISH.value
            regime_conf = 72
            regime_reason = f"Nifty {nifty_change_pct:+.2f}% mild bearish drift (A/D {ad_ratio})."
        else:
            regime = MarketRegime.SIDEWAYS.value
            regime_conf = 70
            regime_reason = f"Nifty {nifty_change_pct:+.2f}% range-bound (A/D {ad_ratio})."

        # Symbol-level highlights (top volume/breakout movers)
        symbol_reports: List[Dict[str, Any]] = []
        for sym, q in quotes.items():
            if sym.upper() in ("NIFTY", "BANKNIFTY", "INDIAVIX"):
                continue
            hist = candles_map.get(sym.upper()) or {}
            candles = hist.get("candles") or []
            if candles:
                rep = self.analyze_symbol_microstructure(
                    sym, q, candles, data_status=hist.get("data_status", q.status.value), now_ist=now
                )
                symbol_reports.append(rep)
        symbol_reports.sort(key=lambda r: (r.get("volume_analysis", {}).get("rvol", 0), r.get("confidence", 0)), reverse=True)

        return {
            "timestamp": now.isoformat(),
            "regime": {
                "label": regime,
                "confidence": regime_conf,
                "nifty_change_pct": round(nifty_change_pct, 2),
                "summary": regime_reason,
                "evidence": [
                    *vix_intel.get("evidence", []),
                    *breadth.get("evidence", []),
                    *(fii_dii.get("evidence", [])[:1]),
                ],
            },
            "fii_dii": fii_dii,
            "india_vix": vix_intel,
            "breadth_and_sectors": breadth,
            "options_intelligence": options_intel,
            "symbol_microstructure": symbol_reports[:8],
        }
