"""Kotak Neo Primary Market Data Provider (kotakneoapi / neo_api_client).

STRICT SAFETY RULE:
- Used EXCLUSIVELY for market data, scrip master, historical candles, and option chains.
- NEVER calls place_order, modify_order, or cancel_order.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.data.rate_limiter import TokenBucketRateLimiter
from app.models.schemas import DataStatus, MarketDataRecord

IST = ZoneInfo("Asia/Kolkata")
log = logging.getLogger("stockyari.data.kotak")

# Minimal benchmark index fallback used ONLY before instrument master DB is synced.
CORE_INDEX_FALLBACK: Dict[str, Dict[str, str]] = {
    "NIFTY": {"exchange_segment": "nse_cm", "instrument_token": "Nifty 50", "fo_segment": "nse_fo"},
    "BANKNIFTY": {"exchange_segment": "nse_cm", "instrument_token": "Nifty Bank", "fo_segment": "nse_fo"},
    "INDIAVIX": {"exchange_segment": "nse_cm", "instrument_token": "India VIX", "fo_segment": "nse_fo"},
    "FINNIFTY": {"exchange_segment": "nse_cm", "instrument_token": "Nifty Fin Service", "fo_segment": "nse_fo"},
    "MIDCPNIFTY": {"exchange_segment": "nse_cm", "instrument_token": "NIFTY MID SELECT", "fo_segment": "nse_fo"},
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
        instrument_master: Optional[Any] = None,
        rate_limiter: Optional[TokenBucketRateLimiter] = None,
    ):
        self.consumer_key = consumer_key or os.getenv("KOTAK_CONSUMER_KEY", "")
        self.environment = environment
        self._client_factory = client_factory
        self.instrument_master = instrument_master
        self.rate_limiter = rate_limiter or TokenBucketRateLimiter(rate_per_sec=8.0, burst=15)
        self.client: Optional[Any] = None
        self.session_active: bool = False
        self.last_login_at: Optional[str] = None
        self.last_error: Optional[str] = None
        self._failure_count: int = 0
        self._circuit_open_until: float = 0.0
        self._cache: Dict[str, MarketDataRecord] = {}

    def set_instrument_master(self, instrument_master: Any) -> None:
        self.instrument_master = instrument_master

    def provider_name(self) -> str:
        return "KOTAK_NEO_API"

    def is_configured(self) -> bool:
        return bool(self.consumer_key)

    def is_healthy(self) -> bool:
        return self.session_active and time.time() >= self._circuit_open_until

    def _build_client(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory(consumer_key=self.consumer_key, environment=self.environment)
        from neo_api_client import NeoAPI
        return NeoAPI(consumer_key=self.consumer_key, environment=self.environment)

    def _resolve_symbol_meta(self, sym: str) -> Tuple[Optional[Dict[str, str]], bool]:
        """Resolve symbol via dynamic InstrumentMasterService first; return (meta, is_valid)."""
        s_u = sym.strip().upper()
        if self.instrument_master is not None and self.instrument_master.has_instruments():
            resolved = self.instrument_master.resolve_for_kotak(s_u)
            if resolved is not None and resolved.get("is_valid"):
                return {
                    "exchange_segment": resolved["exchange_segment"],
                    "instrument_token": resolved["instrument_token"],
                }, True
            if s_u in CORE_INDEX_FALLBACK:
                return CORE_INDEX_FALLBACK[s_u], True
            return None, False

        if s_u in CORE_INDEX_FALLBACK:
            return CORE_INDEX_FALLBACK[s_u], True
        if self.instrument_master is None and s_u == "RELIANCE":
            return {"exchange_segment": "nse_cm", "instrument_token": "2885"}, True
        return {"exchange_segment": "nse_cm", "instrument_token": s_u}, True

    @staticmethod
    def _accepted(response):
        if not isinstance(response, dict) or response.get("error") or response.get("Error"):
            return False
        data = response.get("data", response)
        if not isinstance(data, dict):
            return False
        status = str(data.get("status", "")).lower()
        return status in {"ok", "success", "validated"} or (not status and bool(data.get("token") and data.get("sid")))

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
            if not self._accepted(login_resp):
                raise ValueError("Login rejected")
            validate_resp = client.totp_validate(mpin=client_mpin)
            if not self._accepted(validate_resp):
                raise ValueError("Validation rejected")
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
                "login_status": "ok",
                "validate_status": "validated",
            }
        except Exception as exc:
            self.session_active = False
            self.last_error = f"Kotak Neo TOTP login failed ({type(exc).__name__})"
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
                last_updated_at=cached.last_updated_at or cached.received_timestamp,
            )
        return MarketDataRecord(sym, 0.0, self.provider_name(), now, now, DataStatus.UNAVAILABLE)

    def _parse_quote_row(self, sym: str, row: Dict[str, Any], now: datetime) -> MarketDataRecord:
        ltp = float(row.get("ltp") or row.get("last_traded_price") or 0.0)
        if ltp <= 0:
            raise ValueError(f"Invalid LTP ({ltp}) for {sym}")
        depth_obj = row.get("depth") if isinstance(row.get("depth"), dict) else {}
        raw_buys = depth_obj.get("buy") or row.get("buy_depth") or []
        raw_sells = depth_obj.get("sell") or row.get("sell_depth") or []
        depth_bids = [
            {"price": float(b.get("price") or 0.0), "qty": int(b.get("quantity") or b.get("qty") or 0)}
            for b in (raw_buys[:5] if isinstance(raw_buys, list) else [])
            if float(b.get("price") or 0.0) > 0
        ]
        depth_asks = [
            {"price": float(a.get("price") or 0.0), "qty": int(a.get("quantity") or a.get("qty") or 0)}
            for a in (raw_sells[:5] if isinstance(raw_sells, list) else [])
            if float(a.get("price") or 0.0) > 0
        ]
        bid = float(row.get("best_bid_price") or row.get("bid") or (depth_bids[0]["price"] if depth_bids else ltp))
        ask = float(row.get("best_ask_price") or row.get("ask") or (depth_asks[0]["price"] if depth_asks else ltp))
        bid_qty = int(row.get("best_bid_size") or row.get("total_buy_quantity") or sum(d["qty"] for d in depth_bids) or 0)
        ask_qty = int(row.get("best_ask_size") or row.get("total_sell_quantity") or sum(d["qty"] for d in depth_asks) or 0)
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
            change_pct=float(row["percentage_change"]) if row.get("percentage_change") is not None else None,
            bid_qty=bid_qty,
            ask_qty=ask_qty,
            depth_bids=depth_bids,
            depth_asks=depth_asks,
            last_updated_at=now,
        )
        self._cache[sym] = rec
        return rec

    def get_quote(self, symbol: str) -> MarketDataRecord:
        now = datetime.now(IST)
        sym = symbol.upper()

        meta, is_valid = self._resolve_symbol_meta(sym)
        if not is_valid or meta is None:
            return MarketDataRecord(sym, 0.0, self.provider_name(), now, now, DataStatus.INVALID)

        if not self.is_healthy() or self.client is None:
            return self._cached_or_unavailable(sym, now)

        if not self.rate_limiter.acquire(timeout=2.0):
            self.last_error = "Kotak Neo rate limit reached"
            return self._cached_or_unavailable(sym, now)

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
            rec = self._parse_quote_row(sym, data_list[0], now)
            self._failure_count = 0
            return rec
        except Exception as exc:
            self._record_failure(str(exc))
            return self._cached_or_unavailable(sym, now)

    def get_quotes_batch(self, symbols: List[str], batch_size: int = 50) -> Dict[str, MarketDataRecord]:
        """Batch-fetch quotes for many symbols respecting Kotak Neo API rate limits."""
        now = datetime.now(IST)
        results: Dict[str, MarketDataRecord] = {}
        valid_items: List[Tuple[str, Dict[str, str]]] = []

        for s in symbols:
            sym = s.strip().upper()
            meta, is_valid = self._resolve_symbol_meta(sym)
            if not is_valid or meta is None:
                results[sym] = MarketDataRecord(sym, 0.0, self.provider_name(), now, now, DataStatus.INVALID)
            else:
                valid_items.append((sym, meta))

        if not self.is_healthy() or self.client is None:
            for sym, _ in valid_items:
                results[sym] = self._cached_or_unavailable(sym, now)
            return results

        step = max(1, min(100, int(batch_size)))
        for idx in range(0, len(valid_items), step):
            chunk = valid_items[idx : idx + step]
            if not self.rate_limiter.acquire(timeout=3.0):
                self.last_error = "Kotak Neo batch rate limit reached"
                for sym, _ in chunk:
                    results[sym] = self._cached_or_unavailable(sym, now)
                continue

            tokens_payload = [
                {"instrument_token": meta["instrument_token"], "exchange_segment": meta["exchange_segment"]}
                for _, meta in chunk
            ]
            seg_tok_to_sym = {(meta["exchange_segment"], meta["instrument_token"]): sym for sym, meta in chunk}
            tok_counts: Dict[str, int] = {}
            tok_to_sym: Dict[str, str] = {}
            for sym, meta in chunk:
                t = meta["instrument_token"]
                tok_counts[t] = tok_counts.get(t, 0) + 1
                tok_to_sym[t] = sym
            try:
                resp = self.client.quotes(instrument_tokens=tokens_payload, quote_type="all")
                resp_now = datetime.now(IST)
                data_list = resp.get("data") if isinstance(resp, dict) else resp
                if not isinstance(data_list, list):
                    raise ValueError("Invalid batch quote response from Kotak Neo")
                matched_syms = set()
                for row_idx, row in enumerate(data_list):
                    tok = str(row.get("instrument_token") or row.get("exchange_token") or row.get("pSymbol") or "")
                    seg = str(row.get("exchange_segment") or row.get("eSeg") or "")
                    sym = seg_tok_to_sym.get((seg, tok)) if (seg and tok) else None
                    if not sym and not seg and tok and tok_counts.get(tok, 0) == 1:
                        sym = tok_to_sym.get(tok)
                    if not sym and not tok and not seg and len(data_list) == len(chunk) == 1:
                        sym = chunk[row_idx][0]
                    if not sym:
                        continue
                    try:
                        results[sym] = self._parse_quote_row(sym, row, resp_now)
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

    @staticmethod
    def _map_kotak_interval(interval: str) -> str:
        mapping = {
            "1m": "1min",
            "3m": "3min",
            "5m": "5min",
            "10m": "10min",
            "15m": "15min",
            "30m": "30min",
            "1h": "60min",
            "60m": "60min",
            "1d": "D",
            "day": "D",
            "D": "D",
        }
        return mapping.get(interval, interval)

    def get_historical_candles(self, symbol: str, interval: str = "15m", days: int = 30) -> Optional[List[Dict[str, Any]]]:
        if not self.is_healthy() or self.client is None:
            return None
        sym = symbol.upper()
        meta, is_valid = self._resolve_symbol_meta(sym)
        if not is_valid or meta is None:
            return None
        if not self.rate_limiter.acquire(timeout=2.0):
            return None
        try:
            from_dt = (datetime.now(IST) - timedelta(days=days)).strftime("%Y-%m-%d")
            to_dt = datetime.now(IST).strftime("%Y-%m-%d")
            kotak_interval = self._map_kotak_interval(interval)
            neosymbol = f"{meta['exchange_segment']}|{meta['instrument_token']}"
            try:
                resp = self.client.historical_data(
                    neosymbol=neosymbol,
                    interval=kotak_interval,
                    from_date=from_dt,
                    to_date=to_dt,
                )
            except TypeError:
                resp = self.client.historical_data(
                    exchange_segment=meta["exchange_segment"],
                    instrument_token=meta["instrument_token"],
                    interval=interval,
                    from_date=from_dt,
                    to_date=to_dt,
                )
            candles = resp.get("data") if isinstance(resp, dict) else (resp if isinstance(resp, list) else None)
            return candles if isinstance(candles, list) and candles else None
        except Exception as exc:
            self._record_failure(f"Kotak historical error: {exc}")
            return None

    def get_expiries(self, symbol: str) -> Optional[List[str]]:
        """Fetch available F&O expiry dates via dynamic DB or Kotak Neo v2 expiries() endpoint."""
        sym = symbol.upper()
        if self.instrument_master is not None and self.instrument_master.has_instruments():
            db_exp = self.instrument_master.get_expiries(sym)
            if db_exp:
                return db_exp
        if not self.is_healthy() or self.client is None or not hasattr(self.client, "expiries"):
            return None
        try:
            resp = self.client.expiries(exchange="nse_fo", underlying=sym, instrument_type="option")
            data = resp.get("data") if isinstance(resp, dict) else resp
            if isinstance(data, list) and data:
                return [str(x) for x in data]
            return None
        except Exception as exc:
            self._record_failure(f"Kotak expiries error: {exc}")
            return None

    def get_scrip_master(self, exchange_segment: str = "nse_cm") -> Optional[Any]:
        """Download scrip master CSV URL / file via official Kotak Neo v2 scrip_master()."""
        if not self.is_healthy() or self.client is None or not hasattr(self.client, "scrip_master"):
            return None
        try:
            return self.client.scrip_master(exchange_segment=exchange_segment)
        except Exception as exc:
            self._record_failure(f"Kotak scrip_master error: {exc}")
            return None

    def create_websocket_feed(
        self,
        on_message: Optional[Any] = None,
        on_error: Optional[Any] = None,
        on_open: Optional[Any] = None,
        on_close: Optional[Any] = None,
    ) -> Optional[Any]:
        """Create read-only market data WebSocket stream via official Kotak Neo v2 SDK."""
        if not self.is_healthy() or self.client is None or not hasattr(self.client, "create_websocket"):
            return None
        try:
            return self.client.create_websocket(
                on_message=on_message,
                on_error=on_error,
                on_open=on_open,
                on_close=on_close,
            )
        except Exception as exc:
            self._record_failure(f"Kotak websocket init error: {exc}")
            return None

    def get_option_chain(self, symbol: str, expiry: Optional[str] = None, count: int = 40) -> Optional[List[Dict[str, Any]]]:
        if not self.is_healthy() or self.client is None:
            return None
        try:
            sym = symbol.upper()
            target_expiry = expiry
            if not target_expiry:
                exps = self.get_expiries(sym)
                target_expiry = exps[0] if exps else None
            try:
                resp = self.client.option_chain(
                    exchange="nse_fo",
                    underlying=sym,
                    expiry=target_expiry,
                    instrument_type="option",
                    count=count,
                )
            except TypeError:
                resp = self.client.option_chain(symbol=sym, expiry=target_expiry)
            data = resp.get("data") if isinstance(resp, dict) else (resp if isinstance(resp, list) else None)
            return data if isinstance(data, list) and data else None
        except Exception as exc:
            self._record_failure(f"Kotak option_chain error: {exc}")
            return None
