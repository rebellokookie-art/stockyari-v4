"""Kotak Neo Primary Market Data Provider (kotakneoapi / neo_api_client).

STRICT SAFETY RULE:
- Used EXCLUSIVELY for market data, scrip master, expiries, historical candles,
  option chains, WebSocket streaming, and read-only account limits.
- NEVER calls place_order, modify_order, or cancel_order.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.models.schemas import DataStatus, MarketDataRecord

IST = ZoneInfo("Asia/Kolkata")
log = logging.getLogger("stockyari.data.kotak")

KOTAK_SYMBOL_MAP: Dict[str, Dict[str, str]] = {
    "NIFTY": {"exchange_segment": "nse_cm", "instrument_token": "Nifty 50", "fo_segment": "nse_fo"},
    "BANKNIFTY": {"exchange_segment": "nse_cm", "instrument_token": "Nifty Bank", "fo_segment": "nse_fo"},
    "INDIAVIX": {"exchange_segment": "nse_cm", "instrument_token": "India VIX", "fo_segment": "nse_fo"},
    "RELIANCE": {"exchange_segment": "nse_cm", "instrument_token": "2885", "fo_segment": "nse_fo"},
    "TCS": {"exchange_segment": "nse_cm", "instrument_token": "11536", "fo_segment": "nse_fo"},
    "HDFCBANK": {"exchange_segment": "nse_cm", "instrument_token": "1333", "fo_segment": "nse_fo"},
    "INFY": {"exchange_segment": "nse_cm", "instrument_token": "1594", "fo_segment": "nse_fo"},
    "ICICIBANK": {"exchange_segment": "nse_cm", "instrument_token": "4963", "fo_segment": "nse_fo"},
    "SBIN": {"exchange_segment": "nse_cm", "instrument_token": "3045", "fo_segment": "nse_fo"},
    "TATAMOTORS": {"exchange_segment": "nse_cm", "instrument_token": "3456", "fo_segment": "nse_fo"},
    "TRENT": {"exchange_segment": "nse_cm", "instrument_token": "1964", "fo_segment": "nse_fo"},
    "BHARTIARTL": {"exchange_segment": "nse_cm", "instrument_token": "10604", "fo_segment": "nse_fo"},
    "ITC": {"exchange_segment": "nse_cm", "instrument_token": "1660", "fo_segment": "nse_fo"},
}

KOTAK_INTERVAL_MAP: Dict[str, str] = {
    "1m": "1min",
    "1min": "1min",
    "3m": "3min",
    "3min": "3min",
    "5m": "5min",
    "5min": "5min",
    "10m": "10min",
    "10min": "10min",
    "15m": "15min",
    "15min": "15min",
    "30m": "30min",
    "30min": "30min",
    "60m": "60min",
    "60min": "60min",
    "1h": "60min",
    "1d": "D",
    "D": "D",
    "1w": "W",
    "W": "W",
}


def _parse_exchange_ts(raw_ts: Any, fallback: datetime) -> datetime:
    if not raw_ts:
        return fallback
    if isinstance(raw_ts, (int, float)):
        sec = raw_ts / 1000.0 if raw_ts > 1e12 else float(raw_ts)
        return datetime.fromtimestamp(sec, tz=IST)
    if isinstance(raw_ts, str):
        s = raw_ts.strip()
        for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%d-%m-%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
            try:
                dt = datetime.strptime(s, fmt)
                return dt.replace(tzinfo=IST) if dt.tzinfo is None else dt.astimezone(IST)
            except ValueError:
                continue
        try:
            dt = datetime.fromisoformat(s)
            return dt.replace(tzinfo=IST) if dt.tzinfo is None else dt.astimezone(IST)
        except ValueError:
            return fallback
    return fallback


class KotakNeoMarketDataProvider:
    """Primary market-data provider backed by Kotak-Neo/kotak-neo-python (NeoAPI)."""

    def __init__(
        self,
        consumer_key: str = "",
        environment: str = "prod",
        client_factory: Optional[Any] = None,
    ):
        self.consumer_key = consumer_key or os.getenv("KOTAK_CONSUMER_KEY", "")
        self.environment = environment
        self._client_factory = client_factory
        self.client: Optional[Any] = None
        self.session_active: bool = False
        self.last_login_at: Optional[str] = None
        self.last_error: Optional[str] = None
        self._failure_count: int = 0
        self._circuit_open_until: float = 0.0
        self._cache: Dict[str, MarketDataRecord] = {}
        self._scrip_cache: Dict[str, Dict[str, str]] = {}

    def provider_name(self) -> str:
        return "KOTAK_NEO_API"

    def is_configured(self) -> bool:
        return bool(self.consumer_key)

    def is_healthy(self) -> bool:
        return self.session_active and time.time() >= self._circuit_open_until

    def _has_market_client(self) -> bool:
        """Quotes, expiries, option_chain, scrip_master, and historical_data only need consumer_key."""
        if time.time() < self._circuit_open_until:
            return False
        if self.client is not None:
            return True
        if self.is_configured():
            try:
                self.client = self._build_client()
                return True
            except Exception as exc:
                self._record_failure(f"Kotak Neo client init failed: {exc}")
        return False

    def _build_client(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory(consumer_key=self.consumer_key, environment=self.environment)
        from neo_api_client import NeoAPI
        return NeoAPI(consumer_key=self.consumer_key, environment=self.environment)

    def login_totp(
        self,
        totp: str,
        mobile_number: str = "",
        ucc: str = "",
        mpin: str = "",
        consumer_key: str = "",
    ) -> Dict[str, Any]:
        if consumer_key:
            self.consumer_key = consumer_key
        mobile = mobile_number or os.getenv("KOTAK_MOBILE_NUMBER", "")
        client_ucc = ucc or os.getenv("KOTAK_UCC", "")
        client_mpin = mpin or os.getenv("KOTAK_MPIN", "")

        if not self.consumer_key or not mobile or not client_ucc or not totp or not client_mpin:
            self.session_active = False
            self.last_error = "Missing Kotak Neo credentials (consumer_key, mobile_number, ucc, totp, or mpin)."
            return {"ok": False, "error": self.last_error}

        try:
            client = self._build_client()
            login_resp = client.totp_login(mobile_number=mobile, ucc=client_ucc, totp=totp.strip())
            validate_resp = client.totp_validate(mpin=client_mpin)
            self.client = client
            self.session_active = True
            self._failure_count = 0
            self._circuit_open_until = 0.0
            self.last_login_at = datetime.now(IST).isoformat()
            self.last_error = None
            return {
                "ok": True,
                "provider": self.provider_name(),
                "logged_in_at": self.last_login_at,
                "session_active": True,
                "login_status": str(login_resp)[:120],
                "validate_status": str(validate_resp)[:120],
            }
        except Exception as exc:
            self.session_active = False
            self.last_error = f"Kotak Neo TOTP login failed: {exc}"
            log.warning(self.last_error)
            return {"ok": False, "error": self.last_error}

    def _record_failure(self, reason: str) -> None:
        self._failure_count += 1
        self.last_error = reason
        if self._failure_count >= 3:
            self._circuit_open_until = time.time() + 60.0
            log.warning("Kotak Neo circuit breaker opened for 60s after %d failures.", self._failure_count)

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

    def resolve_instrument(self, symbol: str, exchange_segment: str = "nse_cm") -> Dict[str, str]:
        sym = symbol.upper().strip()
        if sym in KOTAK_SYMBOL_MAP:
            return KOTAK_SYMBOL_MAP[sym]
        if sym in self._scrip_cache:
            return self._scrip_cache[sym]
        if self._has_market_client() and self.client is not None and hasattr(self.client, "search_scrip"):
            try:
                res = self.client.search_scrip(exchange_segment=exchange_segment, symbol=sym)
                rows = res.get("data") if isinstance(res, dict) else res
                if isinstance(rows, list) and rows:
                    first = rows[0]
                    tok = str(first.get("pSymbol") or first.get("instrument_token") or first.get("token") or sym)
                    meta = {"exchange_segment": exchange_segment, "instrument_token": tok, "fo_segment": "nse_fo"}
                    self._scrip_cache[sym] = meta
                    return meta
            except Exception as exc:
                log.debug("Kotak search_scrip failed for %s: %s", sym, exc)
        return {"exchange_segment": exchange_segment, "instrument_token": sym, "fo_segment": "nse_fo"}

    def get_scrip_master(self, exchange_segment: str = "nse_cm") -> Optional[Any]:
        if not self._has_market_client() or self.client is None:
            return None
        try:
            return self.client.scrip_master(exchange_segment=exchange_segment)
        except Exception as exc:
            self._record_failure(f"Kotak scrip_master error: {exc}")
            return None

    def get_quote(self, symbol: str) -> MarketDataRecord:
        now = datetime.now(IST)
        sym = symbol.upper()

        if not self.is_healthy() or self.client is None:
            return self._cached_or_unavailable(sym, now)

        meta = self.resolve_instrument(sym)
        try:
            resp = self.client.quotes(
                instrument_tokens=[
                    {
                        "instrument_token": meta["instrument_token"],
                        "exchange_segment": meta["exchange_segment"],
                    }
                ],
                quote_type="all",
            )
            data_list = resp.get("data") if isinstance(resp, dict) else resp
            if not data_list or not isinstance(data_list, list):
                raise ValueError(f"Empty Kotak quote response for {sym}")
            row = data_list[0]
            ltp = float(row.get("ltp") or row.get("last_traded_price") or 0.0)
            if ltp <= 0:
                raise ValueError(f"Invalid LTP ({ltp}) for {sym}")
            bid = float(row.get("best_bid_price") or row.get("bid") or ltp)
            ask = float(row.get("best_ask_price") or row.get("ask") or ltp)
            vol = int(row.get("volume") or row.get("last_traded_quantity") or 0)
            exch_ts = _parse_exchange_ts(
                row.get("exchange_timestamp") or row.get("ltt") or row.get("last_traded_time") or row.get("timestamp"),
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
            )
            self._cache[sym] = rec
            self._failure_count = 0
            return rec
        except Exception as exc:
            self._record_failure(str(exc))
            return self._cached_or_unavailable(sym, now)

    def get_historical_candles(self, symbol: str, interval: str = "15m", days: int = 30) -> Optional[List[Dict[str, Any]]]:
        if not self.is_healthy() or self.client is None:
            return None
        try:
            sym = symbol.upper()
            meta = self.resolve_instrument(sym)
            neosymbol = f"{meta['exchange_segment']}|{meta['instrument_token']}"
            sdk_interval = KOTAK_INTERVAL_MAP.get(interval, interval)
            resp = self.client.historical_data(
                neosymbol=neosymbol,
                interval=sdk_interval,
                from_date=(datetime.now(IST) - timedelta(days=days)).strftime("%Y-%m-%d"),
                to_date=datetime.now(IST).strftime("%Y-%m-%d"),
            )
            candles = resp.get("data") if isinstance(resp, dict) else resp
            return candles if isinstance(candles, list) and candles else None
        except Exception as exc:
            self._record_failure(f"Kotak historical error: {exc}")
            return None

    def get_expiries(self, symbol: str, instrument_type: str = "option") -> Optional[List[str]]:
        if not self.is_healthy() or self.client is None:
            return None
        try:
            sym = symbol.upper()
            resp = self.client.expiries(exchange="nse_fo", underlying=sym, instrument_type=instrument_type)
            data = resp.get("data") if isinstance(resp, dict) else resp
            if isinstance(data, list) and data:
                return [str(x.get("expiry") if isinstance(x, dict) else x) for x in data]
            return None
        except Exception as exc:
            self._record_failure(f"Kotak expiries error: {exc}")
            return None

    def get_option_chain(self, symbol: str, expiry: Optional[str] = None, count: int = 40) -> Optional[Any]:
        if not self.is_healthy() or self.client is None:
            return None
        try:
            sym = symbol.upper()
            resp = self.client.option_chain(
                exchange="nse_fo",
                underlying=sym,
                expiry=expiry,
                instrument_type="option",
                count=count,
            )
            if isinstance(resp, dict):
                data = resp.get("data") or resp.get("chain")
                if isinstance(data, list) and data:
                    return resp if ("spot" in resp or "expiry" in resp or "lot_size" in resp) else data
            elif isinstance(resp, list) and resp:
                return resp
            return None
        except Exception as exc:
            self._record_failure(f"Kotak option_chain error: {exc}")
            return None

    def get_account_limits(self) -> Optional[Dict[str, Any]]:
        """Read-only account balance / margin limits when 2FA session is active."""
        if not self.is_healthy() or self.client is None or not hasattr(self.client, "limits"):
            return None
        try:
            resp = self.client.limits()
            if not isinstance(resp, dict) or resp.get("Error") or resp.get("Error Message"):
                return None
            net = resp.get("Net") or resp.get("net") or resp.get("cash") or resp.get("available_cash")
            if net is None and isinstance(resp.get("data"), dict):
                net = resp["data"].get("Net") or resp["data"].get("available_cash")
            if net is None:
                return None
            return {
                "source": self.provider_name(),
                "is_simulated": False,
                "available_capital": float(net),
                "raw": resp,
            }
        except Exception as exc:
            log.debug("Kotak limits() unavailable: %s", exc)
            return None

    def update_from_ws_tick(self, symbol: str, tick: Dict[str, Any]) -> Optional[MarketDataRecord]:
        """Updates internal live quote cache from an SFeedWebSocket tick."""
        now = datetime.now(IST)
        sym = symbol.upper()
        ltp = float(tick.get("ltp") or tick.get("lp") or tick.get("last_traded_price") or 0.0)
        if ltp <= 0:
            return None
        exch_ts = _parse_exchange_ts(tick.get("ltt") or tick.get("exchange_timestamp") or tick.get("ts"), now)
        delay_s = max(0.0, (now - exch_ts).total_seconds())
        rec = MarketDataRecord(
            symbol=sym,
            ltp=ltp,
            source=f"{self.provider_name()}_WS",
            exchange_timestamp=exch_ts,
            received_timestamp=now,
            status=DataStatus.DELAYED if delay_s > 5.0 else DataStatus.LIVE,
            bid=float(tick.get("bp") or tick.get("best_bid_price") or ltp),
            ask=float(tick.get("sp") or tick.get("best_ask_price") or ltp),
            volume=int(tick.get("v") or tick.get("volume") or 0),
        )
        self._cache[sym] = rec
        return rec

    async def stream_symbols_sfeed(
        self,
        symbols: List[str],
        on_tick: Optional[Callable[[MarketDataRecord], Any]] = None,
        max_messages: Optional[int] = None,
    ) -> int:
        """Streams live ticks via official NeoAPI.create_websocket() (SFeedWebSocket)."""
        if not self.is_healthy() or self.client is None or not hasattr(self.client, "create_websocket"):
            return 0
        from neo_api_client.websocket.feed import WsToken

        token_to_sym: Dict[str, str] = {}
        tokens = []
        for s in symbols:
            meta = self.resolve_instrument(s)
            tok = meta["instrument_token"]
            token_to_sym[tok] = s.upper()
            tokens.append(WsToken(meta["exchange_segment"], tok))

        count = 0
        async with self.client.create_websocket() as ws:
            await ws.subscribe_scrips(tokens)
            async for message in ws:
                if isinstance(message, dict):
                    tok = str(message.get("tk") or message.get("instrument_token") or "")
                    sym = token_to_sym.get(tok, tok)
                    rec = self.update_from_ws_tick(sym, message)
                    if rec and on_tick:
                        on_tick(rec)
                count += 1
                if max_messages is not None and count >= max_messages:
                    break
        return count
