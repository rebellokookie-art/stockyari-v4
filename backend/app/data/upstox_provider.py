"""Upstox Secondary/Backup Market Data Provider (Upstox API v2/v3).

Used ONLY for live quotes, historical candles, instrument master backup, and option chain data.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import threading
import time
import uuid
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

from app.data.kotak_neo_provider import SymbolUnavailable, quote_freshness
from app.data.rate_limiter import TokenBucketRateLimiter
from app.models.schemas import DataStatus, MarketDataRecord

IST = ZoneInfo("Asia/Kolkata")
log = logging.getLogger("stockyari.data.upstox")

UPSTOX_BASE_URL = "https://api.upstox.com/v2"
UPSTOX_V3_BASE_URL = "https://api.upstox.com/v3"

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
        if bid > 0 and ask > 0 and bid > ask:
            raise SymbolUnavailable(f"Crossed Upstox bid/ask ({bid} > {ask}) for {sym}")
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
                err_now = datetime.now(IST)
                for sym, _ in chunk:
                    results[sym] = self._cached_or_unavailable(sym, err_now)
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
                    matched_sym: Optional[str] = key_to_sym.get(tok) or key_to_sym.get(resp_key)
                    if not matched_sym:
                        resp_parts = resp_key.upper().split(":")
                        resp_exch = resp_parts[0] if len(resp_parts) > 1 else ""
                        resp_sym = resp_parts[-1]
                        for ikey, sname in key_to_sym.items():
                            ikey_exch = ikey.split("|")[0].upper() if "|" in ikey else ""
                            if ikey == tok or (sname == resp_sym and (not resp_exch or not ikey_exch or ikey_exch == resp_exch)):
                                matched_sym = sname
                                break
                    if not matched_sym:
                        continue
                    try:
                        results[matched_sym] = self._parse_quote_obj(matched_sym, quote_obj, resp_now)
                        matched_syms.add(matched_sym)
                    except Exception:
                        results[matched_sym] = self._cached_or_unavailable(matched_sym, resp_now)
                for sym, _ in chunk:
                    if sym not in matched_syms and sym not in results:
                        results[sym] = self._cached_or_unavailable(sym, resp_now)
                self._failure_count = 0
            except Exception as exc:
                self._record_failure(str(exc))
                err_now = datetime.now(IST)
                for sym, _ in chunk:
                    results[sym] = self._cached_or_unavailable(sym, err_now)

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
            if interval == "day":
                unit, size = "days", "1"
            elif interval in ("60minute", "1h"):
                unit, size = "hours", "1"
            else:
                unit, size = "minutes", interval.removesuffix("minute")
            try:
                today = self._candle_rows(f"{UPSTOX_V3_BASE_URL}/historical-candle/intraday/{encoded}/{unit}/{size}")
            except Exception as exc:
                self.last_error = f"Upstox intraday candles: {type(exc).__name__}"
                today = []
            if interval in ("5minute", "15minute", "60minute", "1h"):
                url = f"{UPSTOX_V3_BASE_URL}/historical-candle/{encoded}/{unit}/{size}/{to_date}/{from_date}"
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

    def get_authorized_ws_url(self) -> Optional[str]:
        """Authorize a one-time Upstox Market Data Feed V3 WebSocket URL."""
        if not self.is_healthy():
            return None
        try:
            resp = self._http.get(
                f"{UPSTOX_V3_BASE_URL}/feed/market-data-feed/authorize",
                headers=self._headers(),
            )
            resp.raise_for_status()
            payload = resp.json()
            uri = (payload.get("data") or {}).get("authorized_redirect_uri")
            return str(uri) if uri else None
        except Exception as exc:
            self._record_failure(f"Upstox WS authorize error: {exc}")
            return None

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


class UpstoxFeedV3Client:
    """Async Upstox Market Data Feed V3 WebSocket client with bounded reconnection."""

    def __init__(
        self,
        provider: UpstoxMarketDataProvider,
        reconnect_delay: float = 2.0,
        max_reconnect_attempts: int = 5,
        protobuf_decoder: Optional[Callable[[bytes], Dict[str, Any]]] = None,
    ):
        self.provider = provider
        self.reconnect_delay = max(0.2, float(reconnect_delay))
        self.max_reconnect_attempts = max(1, int(max_reconnect_attempts))
        self._protobuf_decoder = protobuf_decoder
        self._running = False
        self._ws: Optional[Any] = None
        self._stream_task: Optional[asyncio.Task[Any]] = None
        self._stop_event: Optional[asyncio.Event] = None
        self.connected: bool = False
        self.reconnect_count: int = 0
        self.last_error: Optional[str] = None
        self._key_to_symbol: Dict[str, str] = {}

    def _build_instrument_keys(self, symbols: List[str]) -> List[str]:
        keys: List[str] = []
        self._key_to_symbol.clear()
        for sym in symbols:
            s_u = sym.strip().upper()
            ikey, is_valid = self.provider._resolve_instrument_key(s_u)
            if is_valid and ikey:
                keys.append(ikey)
                self._key_to_symbol[ikey] = s_u
        return list(dict.fromkeys(keys))

    @staticmethod
    def build_subscribe_frame(instrument_keys: List[str], mode: str = "full") -> bytes:
        payload = {
            "guid": str(uuid.uuid4()),
            "method": "sub",
            "data": {"mode": mode, "instrumentKeys": instrument_keys},
        }
        return json.dumps(payload).encode("utf-8")

    def decode_message(self, raw: Any) -> Optional[Dict[str, Any]]:
        if isinstance(raw, dict):
            return raw
        if isinstance(raw, str):
            try:
                parsed = json.loads(raw)
                return parsed if isinstance(parsed, dict) else None
            except ValueError:
                return None
        if isinstance(raw, (bytes, bytearray)):
            raw_bytes = bytes(raw)
            try:
                parsed = json.loads(raw_bytes.decode("utf-8"))
                return parsed if isinstance(parsed, dict) else None
            except (UnicodeDecodeError, ValueError):
                if self._protobuf_decoder is not None:
                    return self._protobuf_decoder(raw_bytes)
        return None

    def handle_feed_message(self, msg: Any) -> List[MarketDataRecord]:
        """Normalize Upstox V3 live_feed payloads (ltpc / firstLevelWithGreeks / fullFeed) into MarketDataRecord."""
        decoded = self.decode_message(msg)
        if not decoded or decoded.get("type") != "live_feed":
            return []
        now = datetime.now(IST)
        feeds = decoded.get("feeds") or {}
        if not isinstance(feeds, dict):
            return []
        records: List[MarketDataRecord] = []
        feed_ts = decoded.get("currentTs")
        for ikey, entry in feeds.items():
            sym = self._key_to_symbol.get(ikey)
            if not sym or not isinstance(entry, dict):
                continue
            ff = (entry.get("fullFeed") or {}).get("marketFF") or (entry.get("fullFeed") or {}).get("indexFF") or {}
            fg = entry.get("firstLevelWithGreeks") or {}
            ltpc = entry.get("ltpc") or fg.get("ltpc") or ff.get("ltpc") or {}
            ltp = float(ltpc.get("ltp") or 0.0)
            if ltp <= 0:
                continue
            cp = float(ltpc.get("cp") or 0.0)
            raw_ts = ltpc.get("ltt") or feed_ts
            exch_ts, status = quote_freshness(raw_ts, now)

            quotes_list = (ff.get("marketLevel") or {}).get("bidAskQuote") or []
            first_depth = fg.get("firstDepth") or (quotes_list[0] if quotes_list else {})
            bid = float(first_depth.get("bidP") or ltp)
            ask = float(first_depth.get("askP") or ltp)
            if bid > 0 and ask > 0 and bid > ask:
                continue
            bid_qty = int(float(first_depth.get("bidQ") or 0))
            ask_qty = int(float(first_depth.get("askQ") or 0))
            vol = int(float(ff.get("vtt") or fg.get("vtt") or ltpc.get("ltq") or 0))
            rec = MarketDataRecord(
                symbol=sym,
                ltp=ltp,
                source=self.provider.provider_name(),
                exchange_timestamp=exch_ts,
                received_timestamp=now,
                status=status,
                bid=bid,
                ask=ask,
                volume=vol,
                change_pct=((ltp / cp - 1.0) * 100.0) if cp > 0 else None,
                bid_qty=bid_qty,
                ask_qty=ask_qty,
                last_updated_at=now,
            )
            self.provider._cache[sym] = rec
            records.append(rec)
        return records

    async def _sleep_or_stop(self, delay: float) -> None:
        if self._stop_event is None:
            await asyncio.sleep(delay)
            return
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
        except asyncio.TimeoutError:
            return

    async def stream_symbols(
        self,
        symbols: List[str],
        on_tick: Optional[Callable[[MarketDataRecord], Any]] = None,
        mode: str = "full",
    ) -> None:
        import websockets

        keys = self._build_instrument_keys(symbols)
        if not keys:
            return
        self._running = True
        self._stop_event = asyncio.Event()
        self._stream_task = asyncio.current_task()
        attempt = 0
        try:
            while self._running and attempt <= self.max_reconnect_attempts:
                ws_url = self.provider.get_authorized_ws_url()
                if not ws_url:
                    self.last_error = "Upstox V3 WebSocket authorization failed"
                    attempt += 1
                    if attempt > self.max_reconnect_attempts:
                        break
                    self.reconnect_count += 1
                    await self._sleep_or_stop(min(30.0, self.reconnect_delay * (2 ** (attempt - 1))))
                    continue
                try:
                    async with websockets.connect(ws_url, ping_interval=20, ping_timeout=10) as ws:
                        self._ws = ws
                        self.connected = True
                        await ws.send(self.build_subscribe_frame(keys, mode=mode))
                        async for raw in ws:
                            if not self._running:
                                break
                            for rec in self.handle_feed_message(raw):
                                if on_tick is not None:
                                    res = on_tick(rec)
                                    if inspect.isawaitable(res):
                                        await res
                    if not self._running:
                        break
                    attempt += 1
                    if attempt > self.max_reconnect_attempts:
                        break
                    self.reconnect_count += 1
                    await self._sleep_or_stop(min(30.0, self.reconnect_delay * (2 ** (attempt - 1))))
                except asyncio.CancelledError:
                    self.connected = False
                    if not self._running:
                        break
                    self._running = False
                    raise
                except Exception as exc:
                    self.connected = False
                    self.last_error = f"UpstoxFeedV3 disconnected ({type(exc).__name__})"
                    if not self._running:
                        break
                    attempt += 1
                    if attempt > self.max_reconnect_attempts:
                        break
                    self.reconnect_count += 1
                    await self._sleep_or_stop(min(30.0, self.reconnect_delay * (2 ** (attempt - 1))))
                finally:
                    self.connected = False
                    self._ws = None
        finally:
            self._running = False
            self.connected = False
            self._ws = None
            self._stream_task = None
            self._stop_event = None

    def stop(self) -> None:
        self._running = False
        self.connected = False
        if self._stop_event is not None:
            self._stop_event.set()
        ws = self._ws
        if ws is not None and hasattr(ws, "close"):
            try:
                res = ws.close()
                if inspect.isawaitable(res):
                    asyncio.get_running_loop()
                    asyncio.ensure_future(res)
            except RuntimeError:
                pass
        task = self._stream_task
        try:
            current = asyncio.current_task()
        except RuntimeError:
            current = None
        if task is not None and not task.done() and task is not current:
            task.cancel()

    async def astop(self) -> None:
        task = self._stream_task
        self.stop()
        if task is not None and not task.done():
            try:
                await task
            except asyncio.CancelledError:
                pass


class UpstoxFeedBridge:
    """Thread-safe synchronous bridge for UpstoxFeedV3Client."""

    def __init__(
        self,
        provider: UpstoxMarketDataProvider,
        reconnect_delay: float = 2.0,
        max_reconnect_attempts: int = 5,
    ):
        self.provider = provider
        self.client = UpstoxFeedV3Client(
            provider=provider,
            reconnect_delay=reconnect_delay,
            max_reconnect_attempts=max_reconnect_attempts,
        )
        self._lock = threading.RLock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._subscribed: List[str] = []

    @property
    def connected(self) -> bool:
        return self.client.connected

    @property
    def reconnect_count(self) -> int:
        return self.client.reconnect_count

    @property
    def last_error(self) -> Optional[str]:
        return self.client.last_error

    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def start(self, symbols: List[str], on_tick: Optional[Callable[[MarketDataRecord], Any]] = None) -> bool:
        norm = list(dict.fromkeys(s.strip().upper() for s in symbols if s and s.strip()))
        if not norm or not self.provider.is_healthy():
            return False
        with self._lock:
            if self.is_running() and set(norm) == set(self._subscribed):
                return True
            if self.is_running():
                self.stop()
            self._subscribed = norm
            ready = threading.Event()

            def _runner() -> None:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                self._loop = loop
                ready.set()
                try:
                    loop.run_until_complete(self.client.stream_symbols(self._subscribed, on_tick=on_tick))
                except Exception as exc:
                    self.client.last_error = f"UpstoxFeedBridge exited ({type(exc).__name__})"
                finally:
                    try:
                        loop.close()
                    except Exception:
                        pass
                    self._loop = None

            self._thread = threading.Thread(target=_runner, name="upstox-v3-feed-bridge", daemon=True)
            self._thread.start()
            ready.wait(timeout=2.0)
            return True

    def stop(self, timeout: float = 3.0) -> None:
        with self._lock:
            loop = self._loop
            thread = self._thread
            if loop is not None and loop.is_running():
                try:
                    fut = asyncio.run_coroutine_threadsafe(self.client.astop(), loop)
                    fut.result(timeout=timeout)
                except Exception:
                    self.client.stop()
            else:
                self.client.stop()
            if thread is not None and thread.is_alive():
                thread.join(timeout=timeout)
            self._thread = None
            self._loop = None

    def status(self) -> Dict[str, Any]:
        return {
            "provider": self.provider.provider_name(),
            "running": self.is_running(),
            "connected": self.connected,
            "subscribed_count": len(self._subscribed),
            "reconnect_count": self.reconnect_count,
            "last_error": self.last_error,
        }

