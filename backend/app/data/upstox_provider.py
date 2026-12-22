"""Upstox Secondary/Backup Market Data Provider (Upstox API v2/v3).

Used ONLY for live quotes, historical candles, instrument master backup, and option chain data.
"""

from __future__ import annotations

import logging
from urllib.parse import quote
import os
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import httpx

from app.data.kotak_neo_provider import SymbolUnavailable, quote_freshness
from app.data.rate_limiter import TokenBucketRateLimiter
from app.models.schemas import DataStatus, MarketDataRecord

IST = ZoneInfo("Asia/Kolkata")
log = logging.getLogger("stockyari.data.upstox")

UPSTOX_BASE_URL = "https://api.upstox.com/v2"

# Minimal benchmark index fallback used ONLY before instrument master DB is synced.
CORE_INDEX_FALLBACK: Dict[str, str] = {
    "NIFTY": "NSE_INDEX|Nifty 50",
    "BANKNIFTY": "NSE_INDEX|Nifty Bank",
    "INDIAVIX": "NSE_INDEX|India VIX",
    "FINNIFTY": "NSE_INDEX|Nifty Fin Service",
    "MIDCPNIFTY": "NSE_INDEX|NIFTY MID SELECT",
}


class UpstoxMarketDataProvider:
    """Secondary/Backup market-data provider backed by Upstox REST API v2."""

    def __init__(
        self,
        access_token: str = "",
        http_client: Optional[httpx.Client] = None,
        instrument_master: Optional[Any] = None,
        rate_limiter: Optional[TokenBucketRateLimiter] = None,
    ):
        self.access_token = access_token or os.getenv("UPSTOX_ACCESS_TOKEN", "")
        self._http = http_client or httpx.Client(timeout=8.0)
        self.instrument_master = instrument_master
        self.rate_limiter = rate_limiter or TokenBucketRateLimiter(rate_per_sec=10.0, burst=20)
        self.last_error: Optional[str] = None
        self._failure_count: int = 0
        self._circuit_open_until: float = 0.0
        self._cache: Dict[str, MarketDataRecord] = {}

    def set_instrument_master(self, instrument_master: Any) -> None:
        self.instrument_master = instrument_master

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

    def _resolve_instrument_key(self, symbol: str) -> Tuple[Optional[str], bool]:
        sym = symbol.strip().upper()
        if self.instrument_master is not None and self.instrument_master.has_instruments():
            resolved = self.instrument_master.resolve_for_upstox(sym)
            if resolved is not None and resolved.get("is_valid"):
                return resolved["instrument_key"], True
            if sym in CORE_INDEX_FALLBACK:
                return CORE_INDEX_FALLBACK[sym], True
            return None, False
        if sym in CORE_INDEX_FALLBACK:
            return CORE_INDEX_FALLBACK[sym], True
        if (self.instrument_master is None or not self.instrument_master.has_instruments()) and sym in ("RELIANCE", "TCS"):
            fallback_eq = {"RELIANCE": "NSE_EQ|INE002A01018", "TCS": "NSE_EQ|INE467B01029"}
            return fallback_eq[sym], True
        return None, False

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
                last_updated_at=cached.last_updated_at or cached.received_timestamp,
            )
        return MarketDataRecord(sym, 0.0, self.provider_name(), now, now, DataStatus.UNAVAILABLE)

    def _parse_quote_obj(self, sym: str, quote_obj: Dict[str, Any], now: datetime) -> MarketDataRecord:
        ltp = float(quote_obj.get("last_price") or 0.0)
        if ltp <= 0:
            raise SymbolUnavailable(f"Invalid Upstox LTP {ltp} for {sym}")
        depth = quote_obj.get("depth", {})
        buy_depth = depth.get("buy", [{}])
        sell_depth = depth.get("sell", [{}])
        bid = float(buy_depth[0].get("price", ltp)) if buy_depth else ltp
        ask = float(sell_depth[0].get("price", ltp)) if sell_depth else ltp
        previous = float((quote_obj.get("ohlc") or {}).get("close") or 0)
        vol = int(quote_obj.get("volume") or 0)
        # `timestamp` is when Upstox answered. Only `last_trade_time` shows whether a stock is still trading;
        # an index has no trades of its own, so for one the answer time is the best there is.
        raw_ts = quote_obj.get("last_trade_time")
        if sym in CORE_INDEX_FALLBACK:
            raw_ts = raw_ts or quote_obj.get("timestamp")
        exch_ts, status = quote_freshness(raw_ts, now)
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
            change_pct=(ltp / previous - 1) * 100 if previous > 0 else None,
            bid_qty=int(buy_depth[0].get("quantity") or 0) if buy_depth else 0,
            ask_qty=int(sell_depth[0].get("quantity") or 0) if sell_depth else 0,
            depth_bids=[{"price": d.get("price"), "qty": d.get("quantity")} for d in buy_depth[:5]],
            depth_asks=[{"price": d.get("price"), "qty": d.get("quantity")} for d in sell_depth[:5]],
            last_updated_at=now,
        )
        self._cache[sym] = rec
        return rec

    def get_quote(self, symbol: str) -> MarketDataRecord:
        now = datetime.now(IST)
        sym = symbol.upper()
        instrument_key, is_valid = self._resolve_instrument_key(sym)
        if not is_valid or not instrument_key:
            return MarketDataRecord(sym, 0.0, self.provider_name(), now, now, DataStatus.INVALID)

        if not self.is_healthy():
            return self._cached_or_unavailable(sym, now)

        if not self.rate_limiter.acquire(timeout=2.0):
            self.last_error = "Upstox rate limit reached"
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
            self._failure_count = 0
            now = datetime.now(IST)
            if not quote_obj:
                raise SymbolUnavailable(f"Empty Upstox data for {sym}")
            return self._parse_quote_obj(sym, quote_obj, now)
        except SymbolUnavailable:
            # One stock without a price is not an outage and must not open the circuit breaker.
            return self._cached_or_unavailable(sym, now)
        except Exception as exc:
            self._record_failure(str(exc))
            return self._cached_or_unavailable(sym, now)

    def get_quotes_batch(self, symbols: List[str], batch_size: int = 100) -> Dict[str, MarketDataRecord]:
        now = datetime.now(IST)
        results: Dict[str, MarketDataRecord] = {}
        valid_pairs: List[Tuple[str, str]] = []

        for s in symbols:
            sym = s.strip().upper()
            ikey, is_valid = self._resolve_instrument_key(sym)
            if not is_valid or not ikey:
                results[sym] = MarketDataRecord(sym, 0.0, self.provider_name(), now, now, DataStatus.INVALID)
            else:
                valid_pairs.append((sym, ikey))

        if not self.is_healthy():
            for sym, _ in valid_pairs:
                results[sym] = self._cached_or_unavailable(sym, now)
            return results

        step = max(1, min(500, int(batch_size)))
        for idx in range(0, len(valid_pairs), step):
            chunk = valid_pairs[idx : idx + step]
            if not self.rate_limiter.acquire(timeout=3.0):
                self.last_error = "Upstox batch rate limit reached"
                for sym, _ in chunk:
                    results[sym] = self._cached_or_unavailable(sym, now)
                continue

            key_to_sym = {ikey: sym for sym, ikey in chunk}
            try:
                resp = self._http.get(
                    f"{UPSTOX_BASE_URL}/market-quote/quotes",
                    params={"instrument_key": ",".join(ikey for _, ikey in chunk)},
                    headers=self._headers(),
                )
                resp.raise_for_status()
                payload = resp.json()
                if payload.get("status") != "success":
                    raise ValueError(f"Upstox batch status={payload.get('status')}")
                resp_now = datetime.now(IST)
                data_map = payload.get("data", {})
                matched_syms = set()
                for resp_key, quote_obj in data_map.items():
                    tok = str(quote_obj.get("instrument_token") or resp_key)
                    sym = key_to_sym.get(tok) or key_to_sym.get(resp_key)
                    if not sym:
                        resp_parts = resp_key.upper().split(":")
                        resp_exch = resp_parts[0] if len(resp_parts) > 1 else ""
                        resp_sym = resp_parts[-1]
                        for ikey, sname in key_to_sym.items():
                            ikey_exch = ikey.split("|")[0].upper() if "|" in ikey else ""
                            if ikey == tok or (sname == resp_sym and (not resp_exch or not ikey_exch or ikey_exch == resp_exch)):
                                sym = sname
                                break
                    if not sym:
                        continue
                    try:
                        results[sym] = self._parse_quote_obj(sym, quote_obj, resp_now)
                        matched_syms.add(sym)
                    except Exception:
                        results[sym] = self._cached_or_unavailable(sym, resp_now)
                for sym, _ in chunk:
                    if sym not in matched_syms and sym not in results:
                        results[sym] = self._cached_or_unavailable(sym, now)
                self._failure_count = 0
            except Exception as exc:
                self._record_failure(str(exc))
                for sym, _ in chunk:
                    results[sym] = self._cached_or_unavailable(sym, now)

        return results

    def get_historical_candles(self, symbol: str, interval: str = "30minute", days: int = 30) -> Optional[List[Dict[str, Any]]]:
        if not self.is_healthy():
            return None
        instrument_key, is_valid = self._resolve_instrument_key(symbol)
        if not is_valid or not instrument_key:
            return None
        if not self.rate_limiter.acquire(timeout=2.0):
            return None
        try:
            to_date = datetime.now(IST).strftime("%Y-%m-%d")
            from_date = (datetime.now(IST) - timedelta(days=days)).strftime("%Y-%m-%d")
            encoded = quote(instrument_key, safe="")
            # The historical endpoints leave out the running session, which has an endpoint of its own.
            unit, size = ("days", "1") if interval == "day" else ("minutes", interval.removesuffix("minute"))
            try:
                today = self._candle_rows(f"https://api.upstox.com/v3/historical-candle/intraday/{encoded}/{unit}/{size}")
            except Exception as exc:
                self.last_error = f"Upstox intraday candles: {type(exc).__name__}"
                today = []
            if interval in ("5minute", "15minute"):
                minutes = interval.removesuffix("minute")
                url = f"https://api.upstox.com/v3/historical-candle/{encoded}/minutes/{minutes}/{to_date}/{from_date}"
            else:
                url = f"{UPSTOX_BASE_URL}/historical-candle/{encoded}/{interval}/{to_date}/{from_date}"
            bars = {bar["ts"]: bar for bar in [*self._candle_rows(url), *today]}
            return [bars[ts] for ts in sorted(bars)]
        except Exception as exc:
            self._record_failure(f"Upstox historical error: {exc}")
            return None

    def _candle_rows(self, url: str) -> List[Dict[str, Any]]:
        resp = self._http.get(url, headers=self._headers())
        resp.raise_for_status()
        return [
            {
                "ts": c[0],
                "open": float(c[1]),
                "high": float(c[2]),
                "low": float(c[3]),
                "close": float(c[4]),
                "volume": int(c[5]),
            }
            for c in resp.json().get("data", {}).get("candles", [])
        ]

    def get_option_chain(self, symbol: str, expiry_date: Optional[str] = None) -> Optional[List[Dict[str, Any]]]:
        if not self.is_healthy():
            return None
        instrument_key, is_valid = self._resolve_instrument_key(symbol)
        if not is_valid or not instrument_key:
            return None
        if not self.rate_limiter.acquire(timeout=2.0):
            return None
        try:
            if not expiry_date and self.instrument_master is not None:
                today = datetime.now(IST).date().isoformat()
                expiries = self.instrument_master.get_expiries(symbol)
                expiry_date = min((e for e in expiries if e >= today), default=None)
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
            rows = []
            for item in data or []:
                if "strike" in item:
                    rows.append(item)
                    continue
                row = {"strike": float(item["strike_price"]), "expiry": item.get("expiry") or expiry_date,
                       "spot": item.get("underlying_spot_price")}
                for prefix, key in (("ce", "call_options"), ("pe", "put_options")):
                    leg = item.get(key) or {}
                    market = leg.get("market_data") or {}
                    for field, source in (("ltp", "ltp"), ("oi", "oi"), ("vol", "volume"),
                                          ("bid", "bid_price"), ("ask", "ask_price")):
                        row[f"{prefix}_{field}"] = float(market.get(source) or 0)
                    row[f"{prefix}_iv"] = (leg.get("option_greeks") or {}).get("iv")
                rows.append(row)
            return sorted(rows, key=lambda row: row["strike"]) or None
        except Exception as exc:
            self._record_failure(f"Upstox option_chain error: {exc}")
            return None
