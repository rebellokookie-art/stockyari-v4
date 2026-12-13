"""Upstox Secondary/Backup Market Data Provider (Upstox API v2/v3).

Used ONLY for live quotes, historical candles, and option chain data.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import httpx

from app.data.kotak_neo_provider import _parse_exchange_ts
from app.models.schemas import DataStatus, MarketDataRecord

IST = ZoneInfo("Asia/Kolkata")
log = logging.getLogger("stockyari.data.upstox")

UPSTOX_BASE_URL = "https://api.upstox.com/v2"

UPSTOX_INSTRUMENT_MAP: Dict[str, str] = {
    "NIFTY": "NSE_INDEX|Nifty 50",
    "BANKNIFTY": "NSE_INDEX|Nifty Bank",
    "INDIAVIX": "NSE_INDEX|India VIX",
    "RELIANCE": "NSE_EQ|INE002A01018",
    "TCS": "NSE_EQ|INE467B01029",
    "HDFCBANK": "NSE_EQ|INE040A01034",
    "INFY": "NSE_EQ|INE009A01021",
    "ICICIBANK": "NSE_EQ|INE090A01021",
    "SBIN": "NSE_EQ|INE062A01020",
    "TATAMOTORS": "NSE_EQ|INE155A01022",
    "TRENT": "NSE_EQ|INE849A01020",
    "BHARTIARTL": "NSE_EQ|INE397D01024",
    "ITC": "NSE_EQ|INE154A01025",
    "SUNPHARMA": "NSE_EQ|INE044A01036",
    "TATASTEEL": "NSE_EQ|INE081A01020",
    "NTPC": "NSE_EQ|INE733E01010",
    "MARUTI": "NSE_EQ|INE585B01010",
    "DLF": "NSE_EQ|INE271C01023",
    "NIFTY BANK": "NSE_INDEX|Nifty Bank",
    "NIFTY IT": "NSE_INDEX|Nifty IT",
    "NIFTY AUTO": "NSE_INDEX|Nifty Auto",
    "NIFTY PHARMA": "NSE_INDEX|Nifty Pharma",
    "NIFTY FMCG": "NSE_INDEX|Nifty FMCG",
    "NIFTY METAL": "NSE_INDEX|Nifty Metal",
    "NIFTY ENERGY": "NSE_INDEX|Nifty Energy",
    "NIFTY PSU BANK": "NSE_INDEX|Nifty PSU Bank",
    "NIFTY REALTY": "NSE_INDEX|Nifty Realty",
}


class UpstoxMarketDataProvider:
    """Secondary/Backup market-data provider backed by Upstox REST API v2."""

    def __init__(self, access_token: str = "", http_client: Optional[httpx.Client] = None):
        self.access_token = access_token or os.getenv("UPSTOX_ACCESS_TOKEN", "")
        self._http = http_client or httpx.Client(timeout=5.0)
        self.last_error: Optional[str] = None
        self._failure_count: int = 0
        self._circuit_open_until: float = 0.0
        self._cache: Dict[str, MarketDataRecord] = {}

    def provider_name(self) -> str:
        return "UPSTOX_API"

    def is_configured(self) -> bool:
        return bool(self.access_token)

    def is_healthy(self) -> bool:
        return self.is_configured() and time.time() >= self._circuit_open_until

    def set_access_token(self, token: str) -> None:
        self.access_token = token.strip()
        self._failure_count = 0
        self._circuit_open_until = 0.0
        self.last_error = None

    def _headers(self) -> Dict[str, str]:
        return {
            "Accept": "application/json",
            "Authorization": f"Bearer {self.access_token}",
        }

    def _record_failure(self, reason: str) -> None:
        self._failure_count += 1
        self.last_error = reason
        if self._failure_count >= 3:
            self._circuit_open_until = time.time() + 60.0

    def _cached_or_unavailable(self, sym: str, now: datetime) -> MarketDataRecord:
        cached = self._cache.get(sym)
        if cached and (now - cached.received_timestamp).total_seconds() <= 300:
            return MarketDataRecord(
                symbol=sym,
                ltp=cached.ltp,
                source=self.provider_name(),
                exchange_timestamp=cached.exchange_timestamp,
                received_timestamp=now,
                status=DataStatus.CACHED,
                bid=cached.bid,
                ask=cached.ask,
                volume=cached.volume,
            )
        return MarketDataRecord(sym, 0.0, self.provider_name(), now, now, DataStatus.UNAVAILABLE)

    def get_quote(self, symbol: str) -> MarketDataRecord:
        now = datetime.now(IST)
        sym = symbol.upper()
        instrument_key = UPSTOX_INSTRUMENT_MAP.get(sym)

        if not self.is_healthy() or not instrument_key:
            return self._cached_or_unavailable(sym, now)

        try:
            resp = self._http.get(
                f"{UPSTOX_BASE_URL}/market-quote/quotes",
                params={"instrument_key": instrument_key},
                headers=self._headers(),
            )
            resp.raise_for_status()
            payload = resp.json()
            if payload.get("status") != "success":
                raise ValueError(f"Upstox status={payload.get('status')}")
            data_map = payload.get("data", {})
            quote_obj = next(iter(data_map.values()), None)
            if not quote_obj:
                raise ValueError(f"Empty Upstox data for {sym}")
            ltp = float(quote_obj.get("last_price") or 0.0)
            if ltp <= 0:
                raise ValueError(f"Invalid Upstox LTP {ltp} for {sym}")
            depth = quote_obj.get("depth", {})
            buy_depth = depth.get("buy", []) if isinstance(depth, dict) else []
            sell_depth = depth.get("sell", []) if isinstance(depth, dict) else []
            depth_bids = [
                {"price": float(b.get("price") or 0.0), "qty": int(b.get("quantity") or b.get("qty") or 0)}
                for b in buy_depth[:5]
                if float(b.get("price") or 0.0) > 0
            ]
            depth_asks = [
                {"price": float(a.get("price") or 0.0), "qty": int(a.get("quantity") or a.get("qty") or 0)}
                for a in sell_depth[:5]
                if float(a.get("price") or 0.0) > 0
            ]
            bid = float(depth_bids[0]["price"]) if depth_bids else ltp
            ask = float(depth_asks[0]["price"]) if depth_asks else ltp
            bid_qty = int(quote_obj.get("total_buy_quantity") or sum(d["qty"] for d in depth_bids) or 0)
            ask_qty = int(quote_obj.get("total_sell_quantity") or sum(d["qty"] for d in depth_asks) or 0)
            vol = int(quote_obj.get("volume") or 0)
            exch_ts = _parse_exchange_ts(
                quote_obj.get("timestamp") or quote_obj.get("last_trade_time"),
                now,
            )
            delay_s = max(0.0, (now - exch_ts).total_seconds())
            status = DataStatus.DELAYED if delay_s > 5.0 else DataStatus.LIVE
            rec = MarketDataRecord(
                symbol=sym,
                ltp=ltp,
                source=self.provider_name(),
                exchange_timestamp=exch_ts,
                received_timestamp=now,
                status=status,
                bid=bid,
                ask=ask,
                volume=vol,
                bid_qty=bid_qty,
                ask_qty=ask_qty,
                depth_bids=depth_bids,
                depth_asks=depth_asks,
            )
            self._cache[sym] = rec
            self._failure_count = 0
            return rec
        except Exception as exc:
            self._record_failure(str(exc))
            return self._cached_or_unavailable(sym, now)

    def get_historical_candles(self, symbol: str, interval: str = "30minute", days: int = 30) -> Optional[List[Dict[str, Any]]]:
        if not self.is_healthy():
            return None
        instrument_key = UPSTOX_INSTRUMENT_MAP.get(symbol.upper())
        if not instrument_key:
            return None
        try:
            to_date = datetime.now(IST).strftime("%Y-%m-%d")
            from_date = (datetime.now(IST) - timedelta(days=days)).strftime("%Y-%m-%d")
            resp = self._http.get(
                f"{UPSTOX_BASE_URL}/historical-candle/{instrument_key}/{interval}/{to_date}/{from_date}",
                headers=self._headers(),
            )
            resp.raise_for_status()
            payload = resp.json()
            raw_candles = payload.get("data", {}).get("candles", [])
            return [
                {
                    "ts": c[0],
                    "open": float(c[1]),
                    "high": float(c[2]),
                    "low": float(c[3]),
                    "close": float(c[4]),
                    "volume": int(c[5]),
                }
                for c in reversed(raw_candles)
            ]
        except Exception as exc:
            self._record_failure(f"Upstox historical error: {exc}")
            return None

    def get_option_chain(self, symbol: str, expiry_date: Optional[str] = None) -> Optional[List[Dict[str, Any]]]:
        if not self.is_healthy():
            return None
        instrument_key = UPSTOX_INSTRUMENT_MAP.get(symbol.upper())
        if not instrument_key:
            return None
        try:
            params: Dict[str, str] = {"instrument_key": instrument_key}
            if expiry_date:
                params["expiry_date"] = expiry_date
            resp = self._http.get(
                f"{UPSTOX_BASE_URL}/option/chain",
                params=params,
                headers=self._headers(),
            )
            resp.raise_for_status()
            payload = resp.json()
            data = payload.get("data")
            return data if isinstance(data, list) and data else None
        except Exception as exc:
            self._record_failure(f"Upstox option_chain error: {exc}")
            return None
