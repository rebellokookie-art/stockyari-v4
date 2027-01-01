"""Kotak Neo Primary Market Data Provider (kotakneoapi 3.0.14 / neo_api_client).

STRICT SAFETY RULE:
- Used EXCLUSIVELY for market data, scrip master, historical candles, option chains, and SFeed WebSocket.
- NEVER executes or routes broker orders. PAPER_ONLY mode is immutable.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import math
import os
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from app.data.providers import MarketDataProvider
from app.data.rate_limiter import SharedPacer, TokenBucketRateLimiter
from app.models.schemas import DataStatus, MarketDataRecord
from app.strategies.options import black_scholes_greeks, implied_volatility

IST = ZoneInfo("Asia/Kolkata")
log = logging.getLogger("stockyari.data.kotak")


class RateLimitExceeded(RuntimeError):
    """Raised when the Kotak Neo token-bucket rate limiter cannot acquire a token."""


class SymbolUnavailable(ValueError):
    """The provider answered but has no usable data for this one symbol."""


# Limits measured against the live API in September 2026 by the OpenAlgo project (broker/kotak/api/data.py).
# The official docs say 50 quotes per call, which the API rejects with HTTP 400, and give no history limit.
MAX_QUOTES_PER_CALL = 40
HISTORY_REQUESTS_PER_SEC = 1.0

# The quotes API takes indices by exact name; the numeric tokens in the instrument file do not work there.
CORE_INDEX_FALLBACK: Dict[str, Dict[str, str]] = {
    "NIFTY": {"exchange_segment": "nse_cm", "instrument_token": "Nifty 50", "fo_segment": "nse_fo"},
    "BANKNIFTY": {"exchange_segment": "nse_cm", "instrument_token": "Nifty Bank", "fo_segment": "nse_fo"},
    "INDIAVIX": {"exchange_segment": "nse_cm", "instrument_token": "India VIX", "fo_segment": "nse_fo"},
    "FINNIFTY": {"exchange_segment": "nse_cm", "instrument_token": "Nifty Fin Service", "fo_segment": "nse_fo"},
    "MIDCPNIFTY": {"exchange_segment": "nse_cm", "instrument_token": "NIFTY MID SELECT", "fo_segment": "nse_fo"},
    "NIFTYNXT50": {"exchange_segment": "nse_cm", "instrument_token": "Nifty Next 50", "fo_segment": "nse_fo"},
    "SENSEX": {"exchange_segment": "bse_cm", "instrument_token": "SENSEX", "fo_segment": "bse_fo"},
    "BANKEX": {"exchange_segment": "bse_cm", "instrument_token": "BANKEX", "fo_segment": "bse_fo"},
}

# Kotak Neo historical_data max date range limits per interval (days)
HISTORICAL_MAX_DAYS: Dict[str, int] = {
    "1min": 30,
    "3min": 30,
    "5min": 30,
    "10min": 60,
    "15min": 60,
    "30min": 90,
    "60min": 90,
    "D": 180,
    "W": 180,
}

VALID_EXCHANGE_SEGMENTS = {
    "nse_cm",
    "bse_cm",
    "nse_fo",
    "bse_fo",
    "mcx_fo",
    "nse_com",
    "cde_fo",
}


# How far a broker's clock may run ahead of ours before its timestamp counts as wrong.
MAX_CLOCK_LEAD_SECONDS = 5.0


def quote_freshness(raw_ts: Any, now: datetime) -> Tuple[datetime, DataStatus]:
    """Time of the last trade and whether that is LIVE.

    A missing, zero, unparseable or future timestamp is never LIVE and never fresh enough to trade on.
    A lead of a few seconds is only clock skew, so the trade counts as having happened just now.
    """
    exch_ts, valid = _parse_exchange_ts_with_status(raw_ts, now)
    if not valid or (exch_ts - now).total_seconds() > MAX_CLOCK_LEAD_SECONDS:
        return now - timedelta(seconds=60), DataStatus.DELAYED
    exch_ts = min(exch_ts, now)
    return exch_ts, DataStatus.DELAYED if (now - exch_ts).total_seconds() > 5.0 else DataStatus.LIVE


def _parse_exchange_ts_with_status(raw_ts: Any, fallback: datetime) -> Tuple[datetime, bool]:
    """Parse exchange timestamp. Returns (dt_ist, is_valid_exchange_ts)."""
    if raw_ts is None or raw_ts == "" or str(raw_ts).strip() == "0":
        return fallback, False
    if isinstance(raw_ts, (int, float)):
        if raw_ts <= 0:
            return fallback, False
        sec = raw_ts / 1000.0 if raw_ts > 1e12 else float(raw_ts)
        return datetime.fromtimestamp(sec, tz=IST), True
    if isinstance(raw_ts, str):
        s = raw_ts.strip()
        if s.isdigit():
            val = int(s)
            if val <= 0:
                return fallback, False
            sec = val / 1000.0 if val > 1e12 else float(val)
            return datetime.fromtimestamp(sec, tz=IST), True
        for fmt in (
            "%Y-%m-%dT%H:%M:%S%z",
            "%Y-%m-%dT%H:%M:%S",
            "%d-%m-%Y %H:%M:%S",
            "%Y-%m-%d %H:%M:%S",
        ):
            try:
                dt = datetime.strptime(s, fmt)
                return (dt.replace(tzinfo=IST) if dt.tzinfo is None else dt.astimezone(IST)), True
            except ValueError:
                continue
        try:
            dt = datetime.fromisoformat(s)
            return (dt.replace(tzinfo=IST) if dt.tzinfo is None else dt.astimezone(IST)), True
        except ValueError:
            return fallback, False
    return fallback, False


def _parse_expiry_date(raw_expiry: Any) -> Optional[date]:
    if not raw_expiry:
        return None
    s = str(raw_expiry).strip()
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(s).date()
    except ValueError:
        return None


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None or val == "":
            return default
        f = float(val)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        if val is None or val == "":
            return default
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _extract_depth_level_price(levels: Any, fallback: float) -> float:
    """Extract top-of-book price from SDK DepthLevel list or dict list."""
    if isinstance(levels, list) and levels:
        top = levels[0]
        if isinstance(top, dict):
            p = _safe_float(top.get("price"), 0.0)
        else:
            p = _safe_float(getattr(top, "price", None), 0.0)
        if p > 0:
            return p
    return fallback


class KotakNeoMarketDataProvider(MarketDataProvider):
    """Primary market-data provider backed by official kotakneoapi >= 3.0.14 (NeoAPI)."""

    def __init__(
        self,
        consumer_key: str = "",
        environment: str = "prod",
        client_factory: Optional[Any] = None,
        instrument_master: Optional[Any] = None,
        rate_limiter: Optional[TokenBucketRateLimiter] = None,
        timeout: float = 10.0,
        max_retries: int = 2,
        history_limiter: Optional[Any] = None,
    ):
        self.consumer_key = (consumer_key or os.getenv("KOTAK_CONSUMER_KEY", "")).strip()
        self.environment = environment
        self._client_factory = client_factory
        self.instrument_master = instrument_master
        self.rate_limiter = rate_limiter or TokenBucketRateLimiter(rate_per_sec=15.0, burst=25)
        self.history_limiter = history_limiter or TokenBucketRateLimiter(rate_per_sec=HISTORY_REQUESTS_PER_SEC, burst=1)
        self.timeout = max(1.0, float(timeout))
        self.max_retries = max(0, int(max_retries))
        self.client: Optional[Any] = None
        self.session_active: bool = False
        self.rest_ready: bool = False
        self._login_failed: bool = False
        self.last_login_at: Optional[str] = None
        self.last_error: Optional[str] = None
        self._failure_count: int = 0
        self._circuit_open_until: float = 0.0
        self._cache: Dict[str, MarketDataRecord] = {}
        self._index_history_token: Dict[str, str] = {}
        self._ws_client: Optional[Any] = None

    def set_instrument_master(self, instrument_master: Any) -> None:
        self.instrument_master = instrument_master

    def share_history_allowance(self, ledger: Any) -> None:
        """Take turns with the other process that uses this consumer key."""
        self.history_limiter = SharedPacer(ledger, "kotak_history", HISTORY_REQUESTS_PER_SEC)

    def provider_name(self) -> str:
        return "KOTAK_NEO_API"

    def is_configured(self) -> bool:
        return bool(self.consumer_key)

    def is_healthy(self) -> bool:
        return (self.session_active or self.rest_ready) and time.time() >= self._circuit_open_until

    def is_ws_ready(self) -> bool:
        """SFeedWebSocket requires a completed 2FA session (edit_token & edit_sid)."""
        return self.session_active and self.client is not None and time.time() >= self._circuit_open_until

    def _build_client(self) -> Any:
        if self._client_factory is not None:
            try:
                return self._client_factory(
                    consumer_key=self.consumer_key,
                    environment=self.environment,
                    timeout=self.timeout,
                )
            except TypeError:
                return self._client_factory(
                    consumer_key=self.consumer_key,
                    environment=self.environment,
                )
        from neo_api_client import NeoAPI

        return NeoAPI(
            consumer_key=self.consumer_key,
            environment=self.environment,
            timeout=self.timeout,
        )

    def enable_market_data_only(self, consumer_key: str = "") -> Dict[str, Any]:
        """Initialize REST market-data client using consumer_key only (no 2FA required)."""
        if consumer_key:
            self.consumer_key = consumer_key.strip()
        if not self.consumer_key:
            self.rest_ready = False
            self.last_error = "Missing Kotak Neo consumer_key."
            return {"ok": False, "error": self.last_error}
        try:
            self.client = self._build_client()
            self.rest_ready = True
            self._failure_count = 0
            self._circuit_open_until = 0.0
            self.last_error = None
            return {
                "ok": True,
                "provider": self.provider_name(),
                "mode": "CONSUMER_KEY_REST",
                "session_active": self.session_active,
                "rest_ready": True,
            }
        except Exception as exc:
            self.rest_ready = False
            self.last_error = f"Kotak Neo REST client init failed ({type(exc).__name__})"
            log.warning(self.last_error)
            return {"ok": False, "error": self.last_error}

    def _ensure_rest_client(self) -> bool:
        """Ensure REST client is available for consumer-key-only market-data calls (independent of 2FA)."""
        if time.time() < self._circuit_open_until:
            return False
        if self.client is not None and (self.session_active or self.rest_ready):
            return True
        if self.is_configured():
            res = self.enable_market_data_only()
            return bool(res.get("ok"))
        return False

    def _resolve_symbol_meta(self, sym: str) -> Tuple[Optional[Dict[str, str]], bool]:
        """Resolve an index by name and anything else via the InstrumentMasterService; return (meta, is_valid)."""
        s_u = sym.strip().upper()
        if s_u in CORE_INDEX_FALLBACK:
            return CORE_INDEX_FALLBACK[s_u], True
        if self.instrument_master is not None and self.instrument_master.has_instruments():
            resolved = self.instrument_master.resolve_for_kotak(s_u)
            if resolved is not None and resolved.get("is_valid"):
                seg = str(resolved["exchange_segment"]).strip().lower()
                if seg in VALID_EXCHANGE_SEGMENTS:
                    return {
                        "exchange_segment": seg,
                        "instrument_token": str(resolved["instrument_token"]).strip(),
                    }, True
            return None, False

        if self.instrument_master is None and s_u == "RELIANCE":
            return {"exchange_segment": "nse_cm", "instrument_token": "2885"}, True
        return {"exchange_segment": "nse_cm", "instrument_token": s_u}, True

    @staticmethod
    def _accepted(response: Any) -> bool:
        if not isinstance(response, dict) or response.get("error") or response.get("Error"):
            return False
        if str(response.get("status", "")).upper() == "ERROR":
            return False
        data = response.get("data", response)
        if not isinstance(data, dict):
            return False
        status = str(data.get("status", "")).lower()
        return status in {"ok", "success", "validated"} or (
            not status and bool(data.get("token") and data.get("sid"))
        )

    def login_totp(
        self,
        totp: str = "",
        mobile_number: str = "",
        ucc: str = "",
        mpin: str = "",
        consumer_key: str = "",
    ) -> Dict[str, Any]:
        if consumer_key:
            self.consumer_key = consumer_key.strip()
        mobile = (mobile_number or os.getenv("KOTAK_MOBILE_NUMBER", "")).strip()
        client_ucc = (ucc or os.getenv("KOTAK_UCC", "")).strip()
        client_mpin = (mpin or os.getenv("KOTAK_MPIN", "")).strip()
        totp_code = (totp or "").strip()

        if not totp_code:
            totp_secret = os.getenv("KOTAK_TOTP_SECRET", "").strip()
            if totp_secret:
                try:
                    import pyotp

                    totp_code = pyotp.TOTP(totp_secret.replace(" ", "")).now()
                except Exception:
                    totp_code = ""

        if not self.consumer_key or not mobile or not client_ucc or not totp_code or not client_mpin:
            # Failed 2FA must disable WebSocket/session status without blocking consumer-key REST.
            self.session_active = False
            self._login_failed = True
            self.last_error = (
                "Missing Kotak Neo credentials (consumer_key, mobile_number, ucc, totp, or mpin)."
            )
            return {"ok": False, "error": self.last_error}

        try:
            client = self._build_client()
            login_resp = client.totp_login(mobile_number=mobile, ucc=client_ucc, totp=totp_code)
            if not self._accepted(login_resp):
                raise ValueError("Login rejected")
            validate_resp = client.totp_validate(mpin=client_mpin)
            if not self._accepted(validate_resp):
                raise ValueError("Validation rejected")
            self.client = client
            self.session_active = True
            self.rest_ready = True
            self._login_failed = False
            self._failure_count = 0
            self._circuit_open_until = 0.0
            self.last_login_at = datetime.now(IST).isoformat()
            self.last_error = None
            return {
                "ok": True,
                "provider": self.provider_name(),
                "logged_in_at": self.last_login_at,
                "session_active": True,
                "rest_ready": True,
                "login_status": "ok",
                "validate_status": "validated",
            }
        except Exception as exc:
            # Keep consumer-key-only REST independent of 2FA session failure.
            self.session_active = False
            self._login_failed = True
            self.last_error = f"Kotak Neo TOTP login failed ({type(exc).__name__})"
            log.warning(self.last_error)
            return {"ok": False, "error": self.last_error}

    def _record_failure(self, reason: str) -> None:
        self._failure_count += 1
        self.last_error = reason
        if self._failure_count >= 3:
            self._circuit_open_until = time.time() + 60.0
            log.warning(
                "Kotak Neo circuit breaker opened for 60s after %d failures.",
                self._failure_count,
            )

    def _call_with_retry(
        self,
        fn: Callable[..., Any],
        *args: Any,
        rate_timeout: float = 2.0,
        limiter: Optional[Any] = None,
        backoff: float = 0.15,
        **kwargs: Any,
    ) -> Any:
        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            if not (limiter or self.rate_limiter).acquire(timeout=rate_timeout):
                self.last_error = "Kotak Neo rate limit reached"
                raise RateLimitExceeded(self.last_error)
            try:
                resp = fn(*args, **kwargs)
                err_val = self._error_text(resp).lower()
                if attempt < self.max_retries and any(
                    word in err_val for word in ("rate", "429", "timeout", "too many", "throttl")
                ):
                    time.sleep(backoff * (2**attempt))
                    continue
                return resp
            except RateLimitExceeded:
                raise
            except TypeError:
                raise
            except Exception as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    time.sleep(backoff * (2**attempt))
                    continue
                raise
        if last_exc is not None:
            raise last_exc
        return None

    @staticmethod
    def _error_text(resp: Any) -> str:
        """Error text of a response; the market-data endpoints put theirs under `fault`."""
        if not isinstance(resp, dict):
            return ""
        return str(resp.get("Error") or resp.get("error") or resp.get("fault") or "")

    def _cached_or_unavailable(self, sym: str, now: datetime) -> MarketDataRecord:
        cached = self._cache.get(sym)
        if (
            cached
            and math.isfinite(cached.ltp)
            and cached.ltp > 0
            and (now - cached.received_timestamp).total_seconds() <= 300
            and (now - cached.exchange_timestamp).total_seconds() <= 600
        ):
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
                bid_qty=cached.bid_qty,
                ask_qty=cached.ask_qty,
                depth_bids=cached.depth_bids,
                depth_asks=cached.depth_asks,
                last_updated_at=cached.last_updated_at or cached.received_timestamp,
                change_pct=cached.change_pct,
                ohlc=cached.ohlc,
                high_52w=cached.high_52w,
                low_52w=cached.low_52w,
            )
        return MarketDataRecord(sym, 0.0, self.provider_name(), now, now, DataStatus.UNAVAILABLE)

    def _parse_quote_row(self, sym: str, row: Dict[str, Any], now: datetime) -> MarketDataRecord:
        ltp = _safe_float(row.get("ltp") or row.get("last_traded_price"), 0.0)
        if ltp <= 0:
            raise SymbolUnavailable(f"Invalid LTP ({ltp}) for {sym}")

        raw_depth = row.get("depth")
        depth_obj: Dict[str, Any] = raw_depth if isinstance(raw_depth, dict) else {}
        raw_buys = depth_obj.get("buy") or row.get("buy_depth") or []
        raw_sells = depth_obj.get("sell") or row.get("sell_depth") or []
        depth_bids = [
            {
                "price": _safe_float(b.get("price")),
                "qty": _safe_int(b.get("quantity") or b.get("qty")),
                "orders": _safe_int(b.get("orders")),
            }
            for b in (raw_buys[:5] if isinstance(raw_buys, list) else [])
            if _safe_float(b.get("price")) > 0
        ]
        depth_asks = [
            {
                "price": _safe_float(a.get("price")),
                "qty": _safe_int(a.get("quantity") or a.get("qty")),
                "orders": _safe_int(a.get("orders")),
            }
            for a in (raw_sells[:5] if isinstance(raw_sells, list) else [])
            if _safe_float(a.get("price")) > 0
        ]

        bid = _safe_float(
            row.get("best_bid_price") or row.get("bid") or (depth_bids[0]["price"] if depth_bids else ltp),
            ltp,
        )
        ask = _safe_float(
            row.get("best_ask_price") or row.get("ask") or (depth_asks[0]["price"] if depth_asks else ltp),
            ltp,
        )
        if bid > 0 and ask > 0 and bid > ask:
            raise SymbolUnavailable(f"Crossed bid/ask ({bid} > {ask}) for {sym}")

        bid_qty = _safe_int(
            row.get("best_bid_size")
            or row.get("total_buy")
            or row.get("total_buy_quantity")
            or sum(d["qty"] for d in depth_bids)
        )
        ask_qty = _safe_int(
            row.get("best_ask_size")
            or row.get("total_sell")
            or row.get("total_sell_quantity")
            or sum(d["qty"] for d in depth_asks)
        )
        vol = _safe_int(
            row.get("last_volume") or row.get("volume") or row.get("last_traded_quantity")
        )

        raw_ts = (
            row.get("lstup_time")
            or row.get("exchange_timestamp")
            or row.get("ltt")
            or row.get("last_traded_time")
            or row.get("timestamp")
        )
        exch_ts, status = quote_freshness(raw_ts, now)

        raw_pct = row.get("per_change") if row.get("per_change") is not None else row.get("percentage_change")
        change_pct = _safe_float(raw_pct) if raw_pct is not None else None

        ohlc_parsed: Optional[Dict[str, float]] = None
        if isinstance(row.get("ohlc"), dict):
            o_raw = row["ohlc"]
            o_val = _safe_float(o_raw.get("open"))
            h_val = _safe_float(o_raw.get("high"))
            l_val = _safe_float(o_raw.get("low"))
            c_val = _safe_float(o_raw.get("close"))
            if h_val > 0 or c_val > 0 or o_val > 0:
                ohlc_parsed = {"open": o_val, "high": h_val, "low": l_val, "close": c_val}

        high_52w = _safe_float(row.get("yearly_high") or row.get("year_high") or row.get("52_week_high"), 0.0) or None
        low_52w = _safe_float(row.get("yearly_low") or row.get("year_low") or row.get("52_week_low"), 0.0) or None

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
            last_updated_at=now,
            change_pct=change_pct,
            ohlc=ohlc_parsed,
            high_52w=high_52w,
            low_52w=low_52w,
        )
        self._cache[sym] = rec
        return rec

    def get_quote(self, symbol: str) -> MarketDataRecord:
        now = datetime.now(IST)
        sym = symbol.upper()

        meta, is_valid = self._resolve_symbol_meta(sym)
        if not is_valid or meta is None:
            return MarketDataRecord(sym, 0.0, self.provider_name(), now, now, DataStatus.INVALID)

        if not self._ensure_rest_client() or self.client is None:
            return self._cached_or_unavailable(sym, now)

        try:
            resp = self._call_with_retry(
                self.client.quotes,
                instrument_tokens=[
                    {
                        "instrument_token": meta["instrument_token"],
                        "exchange_segment": meta["exchange_segment"],
                    }
                ],
                quote_type="all",
                rate_timeout=2.0,
            )
            resp_now = datetime.now(IST)
            error = self._error_text(resp)
            if error:
                raise SymbolUnavailable(error) if "neosymbol" in error.lower() else ValueError(error)
            data_list = resp.get("data") if isinstance(resp, dict) else resp
            if not isinstance(data_list, list):
                raise ValueError(f"Invalid Kotak quote response for {sym}")
            self._failure_count = 0
            if not data_list:
                raise SymbolUnavailable(f"Empty Kotak quote response for {sym}")
            return self._parse_quote_row(sym, data_list[0], resp_now)
        except RateLimitExceeded:
            return self._cached_or_unavailable(sym, datetime.now(IST))
        except SymbolUnavailable:
            # An illiquid or suspended stock is not an outage and must not open the circuit breaker.
            return self._cached_or_unavailable(sym, datetime.now(IST))
        except Exception as exc:
            self._record_failure(str(exc))
            return self._cached_or_unavailable(sym, datetime.now(IST))

    def get_quotes_batch(self, symbols: List[str], batch_size: int = 50) -> Dict[str, MarketDataRecord]:
        """Batch-fetch quotes for many symbols within Kotak Neo's per-call and per-second limits."""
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

        if not self._ensure_rest_client() or self.client is None:
            for sym, _ in valid_items:
                results[sym] = self._cached_or_unavailable(sym, now)
            return results

        step = max(1, min(MAX_QUOTES_PER_CALL, int(batch_size)))
        for idx in range(0, len(valid_items), step):
            chunk = valid_items[idx : idx + step]
            tokens_payload = [
                {"instrument_token": meta["instrument_token"], "exchange_segment": meta["exchange_segment"]}
                for _, meta in chunk
            ]
            seg_tok_to_sym = {
                (meta["exchange_segment"].lower(), str(meta["instrument_token"])): sym
                for sym, meta in chunk
            }
            tok_counts: Dict[str, int] = {}
            tok_to_sym: Dict[str, str] = {}
            for sym, meta in chunk:
                t = str(meta["instrument_token"])
                tok_counts[t] = tok_counts.get(t, 0) + 1
                tok_to_sym[t] = sym
            try:
                resp = self._call_with_retry(
                    self.client.quotes,
                    instrument_tokens=tokens_payload,
                    quote_type="all",
                    rate_timeout=3.0,
                )
                resp_now = datetime.now(IST)
                err_text = self._error_text(resp)
                if err_text:
                    if "neosymbol" in err_text.lower():
                        raise SymbolUnavailable(err_text)
                    raise ValueError(err_text)
                data_list = resp.get("data") if isinstance(resp, dict) else resp
                if not isinstance(data_list, list):
                    raise ValueError("Invalid batch quote response from Kotak Neo")
                matched_syms = set()
                for row_idx, row in enumerate(data_list):
                    if not isinstance(row, dict):
                        continue
                    tok = str(
                        row.get("instrument_token")
                        or row.get("exchange_token")
                        or row.get("pSymbol")
                        or ""
                    ).strip()
                    seg = str(
                        row.get("exchange_segment")
                        or row.get("exchange")
                        or row.get("eSeg")
                        or ""
                    ).strip().lower()
                    matched_sym: Optional[str] = seg_tok_to_sym.get((seg, tok)) if (seg and tok) else None
                    if not matched_sym and tok and tok_counts.get(tok, 0) == 1:
                        matched_sym = tok_to_sym.get(tok)
                    if not matched_sym and not tok and not seg and len(data_list) == len(chunk) == 1:
                        matched_sym = chunk[row_idx][0]
                    if not matched_sym:
                        continue
                    try:
                        results[matched_sym] = self._parse_quote_row(matched_sym, row, resp_now)
                        matched_syms.add(matched_sym)
                    except Exception:
                        results[matched_sym] = self._cached_or_unavailable(matched_sym, resp_now)
                for sym, _ in chunk:
                    if sym not in matched_syms and sym not in results:
                        results[sym] = self._cached_or_unavailable(sym, resp_now)
                self._failure_count = 0
            except (RateLimitExceeded, SymbolUnavailable):
                err_now = datetime.now(IST)
                for sym, _ in chunk:
                    results[sym] = self._cached_or_unavailable(sym, err_now)
            except Exception as exc:
                self._record_failure(str(exc))
                err_now = datetime.now(IST)
                for sym, _ in chunk:
                    results[sym] = self._cached_or_unavailable(sym, err_now)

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
            "1w": "W",
            "W": "W",
        }
        return mapping.get(interval, interval)

    @staticmethod
    def _normalize_candles(raw_candles: Any) -> Optional[List[Dict[str, Any]]]:
        """Normalize SDK 3.0.14 positional rows [ts, o, h, l, c, v, oi?] and legacy dict rows."""
        if not isinstance(raw_candles, list) or not raw_candles:
            return None
        normalized: List[Dict[str, Any]] = []
        for item in raw_candles:
            if isinstance(item, (list, tuple)) and len(item) >= 5:
                ts = str(item[0])
                o = _safe_float(item[1])
                h = _safe_float(item[2])
                low_px = _safe_float(item[3])
                c = _safe_float(item[4])
                v = max(0, _safe_int(item[5])) if len(item) > 5 else 0
                if c <= 0 or h < low_px:
                    continue
                # Kotak's opening bar can take its open from the pre-open auction, outside the bar's own range.
                h, low_px = max(h, o, c), min(low_px, c) if o <= 0 else min(low_px, o, c)
                row_dict: Dict[str, Any] = {
                    "ts": ts,
                    "open": o,
                    "high": h,
                    "low": low_px,
                    "close": c,
                    "volume": v,
                }
                if len(item) > 6 and item[6] is not None:
                    row_dict["oi"] = _safe_int(item[6])
                normalized.append(row_dict)
            elif isinstance(item, dict):
                c = _safe_float(item.get("close"))
                o = _safe_float(item.get("open"), c)
                h = _safe_float(item.get("high"), max(o, c))
                low_px = _safe_float(item.get("low"), min(o, c))
                v = _safe_int(item.get("volume"))
                if c <= 0 or h < low_px:
                    continue
                normalized.append({
                    "ts": str(item.get("ts") or item.get("timestamp") or ""),
                    "open": o,
                    "high": h,
                    "low": low_px,
                    "close": c,
                    "volume": v,
                })
        if not normalized:
            return None
        dedup: Dict[str, Dict[str, Any]] = {}
        for idx, bar in enumerate(normalized):
            ts_k = bar.get("ts") or f"__idx_{idx}"
            dedup[ts_k] = bar
        ordered = list(dedup.values())

        def _ts_sort_key(bar: Dict[str, Any]) -> Tuple[int, str]:
            raw_ts = str(bar.get("ts") or "").strip()
            for candidate in (raw_ts, raw_ts.replace("Z", "+00:00")):
                try:
                    dt = datetime.fromisoformat(candidate)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=IST)
                    return (0, dt.astimezone(IST).isoformat())
                except ValueError:
                    continue
            return (1, raw_ts)

        ordered.sort(key=_ts_sort_key)
        return ordered

    def get_historical_candles(
        self, symbol: str, interval: str = "15m", days: int = 30
    ) -> Optional[List[Dict[str, Any]]]:
        if not self._ensure_rest_client() or self.client is None:
            return None
        sym = symbol.upper()
        meta, is_valid = self._resolve_symbol_meta(sym)
        if not is_valid or meta is None:
            return None
        try:
            kotak_interval = self._map_kotak_interval(interval)
            max_days = HISTORICAL_MAX_DAYS.get(kotak_interval, 30)
            clamped_days = max(1, min(int(days), max_days))
            from_dt = (datetime.now(IST) - timedelta(days=clamped_days)).strftime("%Y-%m-%d")
            to_dt = datetime.now(IST).strftime("%Y-%m-%d")
            for token in self._history_tokens(sym, meta):
                try:
                    resp = self._call_with_retry(
                        self.client.historical_data,
                        neosymbol=f"{meta['exchange_segment']}|{token}",
                        interval=kotak_interval,
                        from_date=from_dt,
                        to_date=to_dt,
                        rate_timeout=5.0,
                        limiter=self.history_limiter,
                        backoff=1.0,
                    )
                except TypeError:
                    resp = self._call_with_retry(
                        self.client.historical_data,
                        exchange_segment=meta["exchange_segment"],
                        instrument_token=token,
                        interval=interval,
                        from_date=from_dt,
                        to_date=to_dt,
                        rate_timeout=5.0,
                        limiter=self.history_limiter,
                        backoff=1.0,
                    )
                candles = self._normalize_candles(self._raw_candles(resp))
                if candles:
                    self._index_history_token[sym] = token
                    return candles
            return None
        except RateLimitExceeded:
            return None
        except Exception as exc:
            # Quotes use another endpoint and must keep flowing, so a history problem never opens the breaker.
            self.last_error = f"Kotak historical error: {exc}"
            return None

    def _history_tokens(self, sym: str, meta: Dict[str, str]) -> List[str]:
        """Identifiers to try for candles. History wants an index's file token or upper-case name, unlike quotes."""
        name = meta["instrument_token"]
        if sym not in CORE_INDEX_FALLBACK:
            return [name]
        listed = self.instrument_master.get_instrument(sym) if self.instrument_master is not None else None
        file_token = (listed or {}).get("kotak_token")
        candidates = (self._index_history_token.get(sym), file_token, name, name.upper())
        return list(dict.fromkeys(token for token in candidates if token))

    @staticmethod
    def _raw_candles(resp: Any) -> Any:
        if isinstance(resp, list):
            return resp
        if not isinstance(resp, dict) or str(resp.get("status", "")).upper() == "ERROR":
            return None
        data = resp.get("data")
        return data.get("candles") if isinstance(data, dict) else data or resp.get("candles")

    @staticmethod
    def _fo_segment(sym: str) -> str:
        return CORE_INDEX_FALLBACK.get(sym, {}).get("fo_segment", "nse_fo")

    def get_expiries(self, symbol: str, instrument_type: str = "option") -> Optional[List[str]]:
        """Fetch live F&O expiry dates from Kotak Neo expiries() REST endpoint (no DB fallback)."""
        sym = symbol.upper()
        if not self._ensure_rest_client() or self.client is None or not hasattr(self.client, "expiries"):
            return None
        try:
            resp = self._call_with_retry(
                self.client.expiries,
                exchange=self._fo_segment(sym),
                underlying=sym,
                instrument_type=instrument_type,
                rate_timeout=2.0,
            )
            if isinstance(resp, dict):
                if resp.get("error") or resp.get("Error") or str(resp.get("status", "")).upper() == "ERROR":
                    return None
                data = resp.get("expiries") if isinstance(resp.get("expiries"), list) else resp.get("data")
            elif isinstance(resp, list):
                data = resp
            else:
                data = None
            if isinstance(data, list) and data:
                cleaned = [str(x).strip() for x in data if str(x).strip()]
                return sorted(set(cleaned)) if cleaned else None
            return None
        except RateLimitExceeded:
            return None
        except Exception as exc:
            self._record_failure(f"Kotak expiries error: {exc}")
            return None

    def get_scrip_master(self, exchange_segment: Optional[str] = "nse_cm") -> Optional[Any]:
        """Download scrip master CSV URL / file via official Kotak Neo scrip_master()."""
        if not self._ensure_rest_client() or self.client is None or not hasattr(self.client, "scrip_master"):
            return None
        try:
            return self._call_with_retry(
                self.client.scrip_master,
                exchange_segment=exchange_segment,
                rate_timeout=2.0,
            )
        except RateLimitExceeded:
            return None
        except Exception as exc:
            self._record_failure(f"Kotak scrip_master error: {exc}")
            return None

    def search_scrip(
        self,
        exchange_segment: str,
        symbol: str = "",
        expiry: Optional[str] = None,
        option_type: Optional[str] = None,
        strike_price: Optional[str] = None,
        ignore_50multiple: bool = True,
    ) -> Optional[List[Dict[str, Any]]]:
        """Search scrips via official Kotak Neo search_scrip() (consumer_key-only)."""
        if not exchange_segment or not self._ensure_rest_client() or self.client is None:
            return None
        if not hasattr(self.client, "search_scrip"):
            return None
        try:
            resp = self._call_with_retry(
                self.client.search_scrip,
                exchange_segment=exchange_segment,
                symbol=symbol,
                expiry=expiry,
                option_type=option_type,
                strike_price=strike_price,
                ignore_50multiple=ignore_50multiple,
                rate_timeout=2.0,
            )
            if isinstance(resp, list):
                return resp
            if isinstance(resp, dict) and isinstance(resp.get("data"), list):
                return resp["data"]
            return None
        except RateLimitExceeded:
            return None
        except Exception as exc:
            self._record_failure(f"Kotak search_scrip error: {exc}")
            return None

    def create_websocket_feed(
        self,
        on_message: Optional[Any] = None,
        on_error: Optional[Any] = None,
        on_open: Optional[Any] = None,
        on_close: Optional[Any] = None,
        **kwargs: Any,
    ) -> Optional[Any]:
        """Create read-only SFeedWebSocket stream via official Kotak Neo 3.0.14 SDK (requires 2FA)."""
        client = self.client
        if client is None or not self.is_ws_ready() or not hasattr(client, "create_websocket"):
            return None
        try:
            sig = inspect.signature(client.create_websocket)
            params = sig.parameters
            if "on_message" in params:
                return client.create_websocket(
                    on_message=on_message,
                    on_error=on_error,
                    on_open=on_open,
                    on_close=on_close,
                )
            return client.create_websocket(**kwargs)
        except Exception as exc:
            self._record_failure(f"Kotak websocket init error: {exc}")
            return None

    @staticmethod
    def _normalize_sdk_option_chain(
        sym: str, data_obj: Dict[str, Any], target_expiry: Optional[str]
    ) -> Optional[Dict[str, Any]]:
        """Normalize SDK 3.0.14 option_chain() dict {common_data, call, put} into strike rows.

        Never fabricates artificial IVs (such as 15.0) or expired chains.
        Computes Black-Scholes IV only when valid spot, expiry, and option price inputs exist.
        """
        now_ist = datetime.now(IST)
        raw_common = data_obj.get("common_data")
        common: Dict[str, Any] = raw_common if isinstance(raw_common, dict) else {}
        raw_calls = data_obj.get("call")
        calls: List[Any] = raw_calls if isinstance(raw_calls, list) else []
        raw_puts = data_obj.get("put")
        puts: List[Any] = raw_puts if isinstance(raw_puts, list) else []
        if not calls and not puts:
            return None

        lot_size = _safe_int(common.get("mktLot"), 0)
        resolved_expiry = str(common.get("expiryDt") or target_expiry or "").strip() or None
        expiry_dt = _parse_expiry_date(resolved_expiry) if resolved_expiry else None
        if resolved_expiry and (expiry_dt is None or expiry_dt < now_ist.date()):
            return None

        spot = _safe_float(
            common.get("spotPrice")
            or common.get("underlyingPrice")
            or common.get("underlyingValue")
            or common.get("ltp")
            or common.get("spot"),
            0.0,
        )
        T = max(1, (expiry_dt - now_ist.date()).days) / 365.0 if expiry_dt is not None else 0.0

        raw_ts = (
            common.get("lstup_time")
            or common.get("last_update_time")
            or common.get("timestamp")
        )
        data_status = "LIVE"
        if raw_ts is None:
            data_status = "DELAYED"  # Kotak sends no chain timestamp, so freshness cannot be proven
        else:
            exch_ts, has_valid_ts = _parse_exchange_ts_with_status(raw_ts, now_ist)
            if not has_valid_ts or (exch_ts - now_ist).total_seconds() > 5.0 or (now_ist - exch_ts).total_seconds() > 5.0:
                data_status = "DELAYED"

        by_strike: Dict[float, Dict[str, Any]] = {}

        def _ensure_row(strike_val: float) -> Dict[str, Any]:
            if strike_val not in by_strike:
                by_strike[strike_val] = {
                    "strike": strike_val,
                    "ce_ltp": 0.0,
                    "pe_ltp": 0.0,
                    "ce_oi": 0,
                    "pe_oi": 0,
                    "ce_vol": 0,
                    "pe_vol": 0,
                    "ce_iv": None,
                    "pe_iv": None,
                }
                if spot > 0:
                    by_strike[strike_val]["spot"] = spot
                if lot_size > 0:
                    by_strike[strike_val]["lot_size"] = lot_size
                if resolved_expiry:
                    by_strike[strike_val]["expiry"] = resolved_expiry
            return by_strike[strike_val]

        for side_key, items in (("ce", calls), ("pe", puts)):
            opt_type = side_key.upper()
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                raw_inst = entry.get("instrument")
                inst: Dict[str, Any] = raw_inst if isinstance(raw_inst, dict) else {}
                raw_quote = entry.get("quote")
                quote: Dict[str, Any] = raw_quote if isinstance(raw_quote, dict) else {}
                raw_oi = entry.get("openInterest")
                oi_obj: Dict[str, Any] = raw_oi if isinstance(raw_oi, dict) else {}
                raw_greeks = entry.get("greeks")
                greeks_obj: Dict[str, Any] = raw_greeks if isinstance(raw_greeks, dict) else {}
                strike = _safe_float(inst.get("strikePrice"))
                if strike <= 0:
                    continue
                row = _ensure_row(strike)
                ltp = _safe_float(quote.get("ltp"))
                row[f"{side_key}_ltp"] = ltp
                row[f"{side_key}_vol"] = _safe_int(quote.get("volume"))
                row[f"{side_key}_oi"] = _safe_int(oi_obj.get("current"))
                row[f"{side_key}_oi_change"] = _safe_int(oi_obj.get("change"))
                row[f"{side_key}_symbol"] = str(inst.get("symbol") or "")

                bid_val = _safe_float(
                    quote.get("bidPrice") or quote.get("bestBidPrice") or quote.get("bid"),
                    0.0,
                )
                ask_val = _safe_float(
                    quote.get("askPrice") or quote.get("bestAskPrice") or quote.get("ask"),
                    0.0,
                )
                if bid_val > 0 and ask_val > 0 and bid_val <= ask_val:
                    row[f"{side_key}_bid"] = bid_val
                    row[f"{side_key}_ask"] = ask_val

                raw_iv = quote.get("iv") or entry.get("iv") or greeks_obj.get("iv")
                iv_val = _safe_float(raw_iv, 0.0) if raw_iv is not None else 0.0
                if iv_val <= 0 and spot > 0 and T > 0 and ltp > 0:
                    computed_iv = implied_volatility(ltp, spot, strike, T, 0.07, opt_type)
                    if computed_iv is not None:
                        iv_val = computed_iv
                if 0.5 <= iv_val <= 300.0:
                    row[f"{side_key}_iv"] = round(iv_val, 2)
                    if spot > 0 and T > 0:
                        row[f"{side_key}_greeks"] = black_scholes_greeks(
                            spot, strike, T, 0.07, iv_val / 100.0, opt_type
                        )

                neo_sym = str(inst.get("neoSymbol") or "")
                if "|" in neo_sym:
                    row[f"{side_key}_token"] = neo_sym.split("|", 1)[1]
                if inst.get("moneyness") == "ATM":
                    row["is_atm"] = True

        rows = [by_strike[k] for k in sorted(by_strike.keys())]
        if not rows:
            return None
        res: Dict[str, Any] = {
            "symbol": sym,
            "chain": rows,
            "data_status": data_status,
            "last_updated_at": now_ist.isoformat(),
        }
        if spot > 0:
            res["spot"] = spot
        if resolved_expiry:
            res["expiry"] = resolved_expiry
        if lot_size > 0:
            res["lot_size"] = lot_size
        return res

    def get_option_chain(
        self, symbol: str, expiry: Optional[str] = None, count: int = 40
    ) -> Optional[Any]:
        if not self._ensure_rest_client() or self.client is None:
            return None
        try:
            sym = symbol.upper()
            target_expiry = expiry
            if not target_expiry:
                exps = self.get_expiries(sym)
                target_expiry = exps[0] if exps else None
            try:
                resp = self._call_with_retry(
                    self.client.option_chain,
                    exchange=self._fo_segment(sym),
                    underlying=sym,
                    expiry=target_expiry,
                    instrument_type="option",
                    count=count,
                    rate_timeout=2.0,
                )
            except TypeError:
                resp = self._call_with_retry(
                    self.client.option_chain,
                    symbol=sym,
                    expiry=target_expiry,
                    rate_timeout=2.0,
                )

            if isinstance(resp, dict):
                if resp.get("error") or resp.get("Error") or str(resp.get("status", "")).upper() == "ERROR":
                    return None
                data = resp.get("data")
                if isinstance(data, dict) and ("call" in data or "put" in data):
                    return self._normalize_sdk_option_chain(sym, data, target_expiry)
                if isinstance(data, list) and data:
                    return data
            if isinstance(resp, list) and resp:
                return resp
            return None
        except RateLimitExceeded:
            return None
        except Exception as exc:
            self._record_failure(f"Kotak option_chain error: {exc}")
            return None


class KotakSFeedClient:
    """Async SFeedWebSocket manager with bounded reconnection and MarketDataRecord cache updates."""

    def __init__(
        self,
        provider: KotakNeoMarketDataProvider,
        reconnect_delay: float = 2.0,
        max_reconnect_attempts: int = 5,
    ):
        self.provider = provider
        self.reconnect_delay = max(0.2, float(reconnect_delay))
        self.max_reconnect_attempts = max(1, int(max_reconnect_attempts))
        self._running = False
        self._ws: Optional[Any] = None
        self._stream_task: Optional[asyncio.Task[Any]] = None
        self._stop_event: Optional[asyncio.Event] = None
        self.connected: bool = False
        self.reconnect_count: int = 0
        self.last_error: Optional[str] = None
        self._token_to_symbol: Dict[str, str] = {}

    def _split_ws_tokens(self, symbols: List[str]) -> Tuple[List[Any], List[Any]]:
        from neo_api_client.websocket.feed import WsToken

        index_tokens: List[Any] = []
        scrip_tokens: List[Any] = []
        seen: set[Tuple[str, str]] = set()
        self._token_to_symbol.clear()
        for sym in symbols:
            s_u = sym.strip().upper()
            meta, is_valid = self.provider._resolve_symbol_meta(s_u)
            if not is_valid or not meta:
                continue
            seg = meta["exchange_segment"]
            tok = str(meta["instrument_token"])
            key = (seg, tok)
            if key in seen:
                continue
            seen.add(key)
            ws_tok = WsToken(seg, tok)
            if s_u in CORE_INDEX_FALLBACK:
                index_tokens.append(ws_tok)
            else:
                scrip_tokens.append(ws_tok)
            self._token_to_symbol[f"{seg}|{tok}"] = s_u
            self._token_to_symbol[tok] = s_u
        return index_tokens, scrip_tokens

    def _build_ws_tokens(self, symbols: List[str]) -> List[Any]:
        index_tokens, scrip_tokens = self._split_ws_tokens(symbols)
        return [*index_tokens, *scrip_tokens]

    def handle_feed_message(self, msg: Any) -> Optional[MarketDataRecord]:
        """Normalize an SFeedScrip / SFeedScripLite / SFeedIndex (or dict) into MarketDataRecord & cache it."""
        now = datetime.now(IST)
        if isinstance(msg, dict):
            tok = str(msg.get("instrument_token") or msg.get("tk") or "")
            seg = str(msg.get("exchange_segment") or msg.get("e") or "")
            ltp = _safe_float(msg.get("last_traded_price") or msg.get("ltp"))
            vol = _safe_int(msg.get("volume_traded_today") or msg.get("volume") or msg.get("v"))
            bid = _safe_float(
                msg.get("buy_price_1")
                or msg.get("best_bid_price")
                or msg.get("bp")
                or _extract_depth_level_price(msg.get("buy"), 0.0),
                ltp,
            )
            ask = _safe_float(
                msg.get("sell_price_1")
                or msg.get("best_ask_price")
                or msg.get("sp")
                or _extract_depth_level_price(msg.get("sell"), 0.0),
                ltp,
            )
            raw_pct = (
                msg.get("net_change_percent")
                if msg.get("net_change_percent") is not None
                else msg.get("net_chg_percent")
            )
            pct = _safe_float(raw_pct) if raw_pct is not None else None
            ts_raw = (
                msg.get("last_update_time")
                or msg.get("last_trade_time")
                or msg.get("exchange_timestamp")
            )
            high_52w = _safe_float(msg.get("yearly_high") or msg.get("year_high"), 0.0) or None
            low_52w = _safe_float(msg.get("yearly_low") or msg.get("year_low"), 0.0) or None
        else:
            tok = str(getattr(msg, "instrument_token", "") or getattr(msg, "token", "") or "")
            seg = str(getattr(msg, "exchange_segment", "") or getattr(msg, "exchange", "") or "")
            ltp = _safe_float(
                getattr(msg, "last_traded_price", None) or getattr(msg, "index_value", None)
            )
            vol = _safe_int(
                getattr(msg, "volume_traded_today", None) or getattr(msg, "volume", 0)
            )
            bid = _safe_float(
                getattr(msg, "buy_price_1", None)
                or getattr(msg, "best_bid_price", None)
                or _extract_depth_level_price(getattr(msg, "buy", None), 0.0),
                ltp,
            )
            ask = _safe_float(
                getattr(msg, "sell_price_1", None)
                or getattr(msg, "best_ask_price", None)
                or _extract_depth_level_price(getattr(msg, "sell", None), 0.0),
                ltp,
            )
            raw_pct = getattr(msg, "net_change_percent", None)
            if raw_pct is None:
                raw_pct = getattr(msg, "net_chg_percent", None)
            pct = _safe_float(raw_pct) if raw_pct is not None else None
            ts_raw = getattr(msg, "last_update_time", None) or getattr(msg, "last_trade_time", None)
            high_52w = _safe_float(getattr(msg, "yearly_high", None), 0.0) or None
            low_52w = _safe_float(getattr(msg, "yearly_low", None), 0.0) or None

        if not math.isfinite(ltp) or ltp <= 0:
            return None
        if bid > 0 and ask > 0 and bid > ask:
            return None
        sym = self._token_to_symbol.get(f"{seg}|{tok}") or self._token_to_symbol.get(tok)
        if not sym:
            return None
        exch_ts, ws_status = quote_freshness(ts_raw, now)
        rec = MarketDataRecord(
            symbol=sym,
            ltp=ltp,
            source=self.provider.provider_name(),
            exchange_timestamp=exch_ts,
            received_timestamp=now,
            status=ws_status,
            bid=bid,
            ask=ask,
            volume=vol,
            last_updated_at=now,
            change_pct=pct,
            high_52w=high_52w,
            low_52w=low_52w,
        )
        self.provider._cache[sym] = rec
        return rec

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
    ) -> None:
        """Connect to SFeedWebSocket, subscribe to symbols, and enforce bounded reconnection."""
        index_tokens, scrip_tokens = self._split_ws_tokens(symbols)
        if not index_tokens and not scrip_tokens:
            return
        self._running = True
        self._stop_event = asyncio.Event()
        self._stream_task = asyncio.current_task()
        attempt = 0
        try:
            while self._running and attempt <= self.max_reconnect_attempts:
                ws = self.provider.create_websocket_feed()
                if ws is None:
                    self.last_error = "Kotak SFeedWebSocket unavailable (2FA session inactive)."
                    self._running = False
                    return
                self._ws = ws
                try:
                    async with ws as stream:
                        self.connected = True
                        if index_tokens:
                            if hasattr(stream, "subscribe_index"):
                                await stream.subscribe_index(index_tokens)
                            else:
                                await stream.subscribe_scrips(index_tokens)
                        if scrip_tokens:
                            await stream.subscribe_scrips(scrip_tokens)
                        async for msg in stream:
                            if not self._running:
                                break
                            rec = self.handle_feed_message(msg)
                            if rec is not None and on_tick is not None:
                                res = on_tick(rec)
                                if inspect.isawaitable(res):
                                    await res
                    # Clean exit from stream (e.g. stop() called or server closed cleanly)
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
                        # Cancelled intentionally by stop()
                        break
                    self._running = False
                    raise
                except Exception as exc:
                    self.connected = False
                    self.last_error = f"SFeedWebSocket disconnected ({type(exc).__name__})"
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
        if ws is not None:
            close_fn = getattr(ws, "close", None) or getattr(ws, "disconnect", None)
            if callable(close_fn):
                try:
                    res = close_fn()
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


class KotakSFeedBridge:
    """Thread-safe synchronous bridge for KotakSFeedClient (official sync-integration pattern).

    Owns one dedicated daemon thread + asyncio event loop per process so the synchronous
    APScheduler worker consumes live SFeed ticks via provider._cache without fork/loop hazards.
    """

    def __init__(
        self,
        provider: KotakNeoMarketDataProvider,
        reconnect_delay: float = 2.0,
        max_reconnect_attempts: int = 5,
    ):
        self.provider = provider
        self.client = KotakSFeedClient(
            provider=provider,
            reconnect_delay=reconnect_delay,
            max_reconnect_attempts=max_reconnect_attempts,
        )
        self._lock = threading.RLock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._subscribed: List[str] = []
        self._on_tick: Optional[Callable[[MarketDataRecord], Any]] = None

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
        if not norm or not self.provider.is_ws_ready():
            return False
        with self._lock:
            if self.is_running() and set(norm) == set(self._subscribed):
                return True
            if self.is_running():
                self.stop()
            self._subscribed = norm
            self._on_tick = on_tick
            ready = threading.Event()
            loop_holder: Dict[str, asyncio.AbstractEventLoop] = {}

            def _runner() -> None:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                loop_holder["loop"] = loop
                self._loop = loop
                ready.set()
                try:
                    loop.run_until_complete(self.client.stream_symbols(self._subscribed, on_tick=self._on_tick))
                except Exception as exc:
                    self.client.last_error = f"SFeedBridge exited ({type(exc).__name__})"
                finally:
                    try:
                        loop.close()
                    except Exception:
                        pass
                    self._loop = None

            self._thread = threading.Thread(target=_runner, name="kotak-sfeed-bridge", daemon=True)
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

