"""Validated Automatic Provider Failover Manager for StockYari V4.

Priority order:
1. Kotak Neo (Primary) -> LIVE / DELAYED
2. Upstox (Secondary/Backup) -> LIVE / DELAYED
3. Real CACHED quote from Kotak/Upstox (never silently replaced with SAMPLE)
4. Explicit DEMO_SAMPLE (preview/UI only when no real/cached data exists, NEVER tradable) or UNAVAILABLE
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.data.kotak_neo_provider import KotakNeoMarketDataProvider
from app.data.providers import DemoMarketDataProvider
from app.data.data_validator import MarketDataValidator, RateLimiter
from app.data.upstox_provider import UpstoxMarketDataProvider
from app.models.schemas import DataStatus, MarketDataRecord

IST = ZoneInfo("Asia/Kolkata")
log = logging.getLogger("stockyari.data.failover")

SECTOR_INDICES = [
    "NIFTY BANK",
    "NIFTY IT",
    "NIFTY AUTO",
    "NIFTY PHARMA",
    "NIFTY FMCG",
    "NIFTY METAL",
    "NIFTY ENERGY",
    "NIFTY PSU BANK",
    "NIFTY REALTY",
]

DEFAULT_UNIVERSE = [
    "NIFTY",
    "BANKNIFTY",
    "INDIAVIX",
    "RELIANCE",
    "TCS",
    "HDFCBANK",
    "INFY",
    "ICICIBANK",
    "SBIN",
    "TATAMOTORS",
    "TRENT",
    "SUNPHARMA",
    "ITC",
    "TATASTEEL",
    "NTPC",
    "DLF",
]


class MarketDataFailoverManager:
    def __init__(
        self,
        kotak: Optional[KotakNeoMarketDataProvider] = None,
        upstox: Optional[UpstoxMarketDataProvider] = None,
        demo: Optional[DemoMarketDataProvider] = None,
    ):
        self.kotak = kotak or KotakNeoMarketDataProvider()
        self.upstox = upstox or UpstoxMarketDataProvider()
        self.demo = demo or DemoMarketDataProvider()
        self.active_provider: str = "DEMO_MODE_SIMULATOR"
        self.active_data_status: str = "DEMO_SAMPLE"
        self.failover_events: List[Dict[str, str]] = []
        self._hist_cache: Dict[str, Dict[str, Any]] = {}
        self._oc_cache: Dict[str, Dict[str, Any]] = {}
        self.validator = MarketDataValidator()
        self.rate_limiter = RateLimiter(max_calls=60, period_seconds=1.0)
        self.instrument_master: Optional[Any] = None

    def _record_failover(self, from_provider: str, to_provider: str, reason: str) -> None:
        evt = {
            "ts": datetime.now(IST).isoformat(),
            "from": from_provider,
            "to": to_provider,
            "reason": reason,
        }
        self.failover_events.append(evt)
        self.failover_events = self.failover_events[-25:]
        log.warning("Market data failover %s -> %s: %s", from_provider, to_provider, reason)

    def get_quote(self, symbol: str, allow_demo_preview: bool = True) -> MarketDataRecord:
        sym = symbol.upper()
        cached_candidates: List[MarketDataRecord] = []

        # 1. Try Primary: Kotak Neo
        if self.kotak.is_healthy() or sym in self.kotak._cache:
            rec = self.kotak.get_quote(sym)
            vrep = self.validator.validate_quote(rec, check_duplicate=False)
            if vrep.valid and rec.status in (DataStatus.LIVE, DataStatus.DELAYED) and rec.ltp > 0:
                self.active_provider = self.kotak.provider_name()
                self.active_data_status = rec.status.value
                return rec
            if rec.status == DataStatus.CACHED and rec.ltp > 0:
                cached_candidates.append(rec)
            if self.kotak.is_healthy():
                self._record_failover(
                    self.kotak.provider_name(),
                    self.upstox.provider_name(),
                    self.kotak.last_error or "Kotak quote unavailable",
                )

        # 2. Try Secondary: Upstox
        if self.upstox.is_healthy() or sym in self.upstox._cache:
            rec = self.upstox.get_quote(sym)
            vrep = self.validator.validate_quote(rec, check_duplicate=False)
            if vrep.valid and rec.status in (DataStatus.LIVE, DataStatus.DELAYED) and rec.ltp > 0:
                self.active_provider = self.upstox.provider_name()
                self.active_data_status = rec.status.value
                return rec
            if rec.status == DataStatus.CACHED and rec.ltp > 0:
                cached_candidates.append(rec)
            if self.upstox.is_healthy():
                self._record_failover(
                    self.upstox.provider_name(),
                    "CACHED" if cached_candidates else "DEMO_SAMPLE",
                    self.upstox.last_error or "Upstox quote unavailable",
                )

        # 3. Preserve real CACHED data rather than silently replacing with sample data
        if cached_candidates:
            newest = max(cached_candidates, key=lambda r: r.exchange_timestamp)
            self.active_provider = newest.source
            self.active_data_status = DataStatus.CACHED.value
            return newest

        # 4. Preview fallback (explicitly marked DEMO_SAMPLE / UNAVAILABLE; blocked by RiskEngine)
        if allow_demo_preview:
            demo_rec = self.demo.get_quote(sym)
            demo_rec.exchange_timestamp = datetime.now(IST)
            demo_rec.received_timestamp = datetime.now(IST)
            self.active_provider = self.demo.provider_name()
            self.active_data_status = "DEMO_SAMPLE"
            return demo_rec

        now = datetime.now(IST)
        self.active_provider = "NONE"
        self.active_data_status = DataStatus.UNAVAILABLE.value
        return MarketDataRecord(sym, 0.0, "UNAVAILABLE", now, now, DataStatus.UNAVAILABLE)

    def attach_instrument_master(self, instrument_master: Any) -> None:
        self.instrument_master = instrument_master

    def get_universe_symbols(
        self,
        exchange: Optional[str] = None,
        segment: str = "EQ",
        sector: Optional[str] = None,
        fo_only: bool = False,
        min_turnover: float = 0.0,
        limit: int = 250,
    ) -> List[str]:
        if self.instrument_master is not None:
            syms = self.instrument_master.get_scan_universe(
                exchange=exchange,
                segment=segment,
                sector=sector,
                fo_only=fo_only,
                min_turnover=min_turnover,
                limit=limit,
            )
            if syms:
                return ["NIFTY", "BANKNIFTY", "INDIAVIX"] + [s for s in syms if s not in ("NIFTY", "BANKNIFTY", "INDIAVIX")]
        return list(DEFAULT_UNIVERSE)

    def get_quotes(self, symbols: Optional[List[str]] = None, allow_demo_preview: bool = True) -> Dict[str, MarketDataRecord]:
        syms = symbols or self.get_universe_symbols(limit=60)
        return {s: self.get_quote(s, allow_demo_preview=allow_demo_preview) for s in syms}

    def get_historical_candles(self, symbol: str, interval: str = "15m", days: int = 30) -> Dict[str, Any]:
        sym = symbol.upper()
        if self.kotak.is_healthy():
            candles = self.kotak.get_historical_candles(sym, interval=interval, days=days)
            if candles:
                res = {"symbol": sym, "data_status": "LIVE", "provider": self.kotak.provider_name(), "candles": candles}
                self._hist_cache[sym] = res
                return res

        if self.upstox.is_healthy():
            upstox_interval = {"5m": "1minute", "15m": "30minute", "1d": "day"}.get(interval, "30minute")
            candles = self.upstox.get_historical_candles(sym, interval=upstox_interval, days=days)
            if candles:
                res = {"symbol": sym, "data_status": "LIVE", "provider": self.upstox.provider_name(), "candles": candles}
                self._hist_cache[sym] = res
                return res

        if sym in self._hist_cache:
            cached = dict(self._hist_cache[sym])
            cached["data_status"] = "CACHED"
            return cached

        # Deterministic synthetic sample series clearly labeled DEMO_SAMPLE for chart UI preview
        base_price = self.demo.DEMO_PRICES.get(sym, 1500.0)
        now = datetime.now(IST)
        candles = []
        price = base_price * 0.96
        for i in range(60):
            ts = (now - timedelta(minutes=(60 - i) * 15)).isoformat()
            wave = math.sin(i / 4.5) * (base_price * 0.004) + (base_price * 0.0006)
            o = round(price, 2)
            c = round(price + wave, 2)
            h = round(max(o, c) * 1.0025, 2)
            l = round(min(o, c) * 0.9975, 2)
            vol = int(12000 + (i % 7) * 4500)
            candles.append({"ts": ts, "open": o, "high": h, "low": l, "close": c, "volume": vol})
            price = c
        return {"symbol": sym, "data_status": "DEMO_SAMPLE", "provider": "DEMO_MODE_SIMULATOR", "candles": candles}

    def _normalize_live_chain(self, sym: str, provider_name: str, raw: Any, expiry: Optional[str]) -> Dict[str, Any]:
        chain = raw.get("chain", raw.get("data", [])) if isinstance(raw, dict) else raw
        spot = float(raw.get("spot") or 0.0) if isinstance(raw, dict) else 0.0
        if spot <= 0:
            q = self.get_quote(sym, allow_demo_preview=False)
            if q.ltp > 0:
                spot = q.ltp
        first = chain[0] if isinstance(chain, list) and chain else {}
        resolved_expiry = (raw.get("expiry") if isinstance(raw, dict) else None) or first.get("expiry") or expiry
        lot_size = (raw.get("lot_size") if isinstance(raw, dict) else None) or first.get("lot_size")
        res: Dict[str, Any] = {
            "symbol": sym,
            "data_status": "LIVE",
            "provider": provider_name,
            "chain": chain,
        }
        if spot > 0:
            res["spot"] = spot
        if resolved_expiry:
            res["expiry"] = resolved_expiry
        if lot_size:
            res["lot_size"] = lot_size
        return res

    def get_option_chain(self, symbol: str = "NIFTY", expiry: Optional[str] = None) -> Dict[str, Any]:
        sym = symbol.upper()
        if self.kotak.is_healthy():
            chain = self.kotak.get_option_chain(sym, expiry=expiry)
            if chain:
                res = self._normalize_live_chain(sym, self.kotak.provider_name(), chain, expiry)
                self._oc_cache[sym] = res
                return res

        if self.upstox.is_healthy():
            chain = self.upstox.get_option_chain(sym, expiry_date=expiry)
            if chain:
                res = self._normalize_live_chain(sym, self.upstox.provider_name(), chain, expiry)
                self._oc_cache[sym] = res
                return res

        if sym in self._oc_cache:
            cached = dict(self._oc_cache[sym])
            cached["data_status"] = "CACHED"
            return cached

        spot = self.demo.DEMO_PRICES.get(sym, 24520.0 if sym == "NIFTY" else 52180.0)
        step = 50 if sym == "NIFTY" else 100
        atm = round(spot / step) * step
        chain = []
        for offset in range(-5, 6):
            strike = atm + offset * step
            dist = abs(strike - spot)
            ce_oi = int(1800000 + max(0, 5 - offset) * 240000 + (800000 if offset == 2 else 0))
            pe_oi = int(1950000 + max(0, 5 + offset) * 260000 + (900000 if offset == -2 else 0))
            ce_ltp = round(max(12.0, (spot - strike) + 145.0 * math.exp(-dist / (step * 4))), 2)
            pe_ltp = round(max(12.0, (strike - spot) + 140.0 * math.exp(-dist / (step * 4))), 2)
            chain.append({
                "strike": strike,
                "ce_oi": ce_oi,
                "pe_oi": pe_oi,
                "ce_vol": ce_oi // 3,
                "pe_vol": pe_oi // 3,
                "ce_ltp": ce_ltp,
                "pe_ltp": pe_ltp,
                "ce_iv": round(13.2 + dist / (step * 15), 2),
                "pe_iv": round(14.1 + dist / (step * 14), 2),
                "is_atm": strike == atm,
            })
        return {"symbol": sym, "spot": spot, "data_status": "DEMO_SAMPLE", "provider": "DEMO_MODE_SIMULATOR", "chain": chain}

    def get_status(self) -> Dict[str, Any]:
        return {
            "active_provider": self.active_provider,
            "data_status": self.active_data_status,
            "kotak_neo": {
                "configured": self.kotak.is_configured(),
                "session_active": self.kotak.session_active,
                "healthy": self.kotak.is_healthy(),
                "last_login_at": self.kotak.last_login_at,
                "last_error": self.kotak.last_error,
            },
            "upstox": {
                "configured": self.upstox.is_configured(),
                "healthy": self.upstox.is_healthy(),
                "last_error": self.upstox.last_error,
            },
            "failover_events": self.failover_events[-10:],
        }
