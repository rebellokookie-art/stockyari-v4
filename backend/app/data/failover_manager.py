"""Validated Automatic Provider Failover Manager for StockYari V5.

Priority order:
1. Kotak Neo (Primary) -> LIVE / DELAYED
2. Upstox (Secondary/Backup) -> LIVE / DELAYED
3. Real CACHED quote from Kotak/Upstox (never silently replaced with SAMPLE; preserves last_updated_at)
4. UNAVAILABLE / INVALID when broker is configured or trading/scanning is requested;
   explicit DEMO_SAMPLE ONLY when unconfigured and allow_demo_preview=True (NEVER tradable).
"""

from __future__ import annotations

import logging
import math
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.data.data_validator import MarketDataValidator
from app.data.kotak_neo_provider import KotakNeoMarketDataProvider, KotakSFeedBridge, _parse_expiry_date
from app.data.nse_calendar import is_nse_trading_day
from app.strategies.options import black_scholes_greeks, implied_volatility
from app.data.providers import DemoMarketDataProvider
from app.data.upstox_provider import UpstoxFeedBridge, UpstoxMarketDataProvider
from app.models.schemas import DataStatus, MarketDataRecord

IST = ZoneInfo("Asia/Kolkata")
log = logging.getLogger("stockyari.data.failover")

CORE_BENCHMARK_SYMBOLS = ["NIFTY", "BANKNIFTY", "INDIAVIX"]

# Brokers serve about one candle request per second, so candles are reused until the bar they end in closes.
CANDLE_REUSE_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "1d": 3600}
UPSTOX_INTERVALS = {"1m": "1minute", "5m": "5minute", "15m": "15minute", "30m": "30minute", "1h": "60minute", "60m": "60minute", "1d": "day"}
BATCH_RETRY_LIMIT = 5  # symbols missing from a batch answer that are asked for once more, one by one
CANDLE_CACHE_SIZE = 256  # about 30 MB; a rotating scan would otherwise cache every listed stock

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

DEFAULT_UNIVERSE = ["NIFTY", "BANKNIFTY", "SENSEX", "INDIAVIX", "RELIANCE", "TCS", "HDFCBANK", "INFY", "ICICIBANK", "SBIN", "TMPV", "TRENT", "SUNPHARMA", "ITC", "TATASTEEL", "NTPC", "DLF"]


class MarketDataFailoverManager:
    def __init__(
        self,
        kotak: Optional[KotakNeoMarketDataProvider] = None,
        upstox: Optional[UpstoxMarketDataProvider] = None,
        demo: Optional[DemoMarketDataProvider] = None,
        instrument_master: Optional[Any] = None,
    ):
        self.kotak = kotak or KotakNeoMarketDataProvider()
        self.upstox = upstox or UpstoxMarketDataProvider()
        self.demo = demo or DemoMarketDataProvider()
        self.instrument_master = instrument_master
        if instrument_master is not None:
            self.kotak.set_instrument_master(instrument_master)
            self.upstox.set_instrument_master(instrument_master)
        self.active_provider: str = "NONE"
        self.active_data_status: str = "UNAVAILABLE"
        self.last_successful_update_at: Optional[str] = None
        self.failover_events: List[Dict[str, str]] = []
        self._hist_cache: Dict[str, Dict[str, Any]] = {}
        self._day_volume_at_fetch: Dict[str, int] = {}
        self._oc_cache: Dict[str, Dict[str, Any]] = {}
        self.validator = MarketDataValidator()
        self.kotak_ws = KotakSFeedBridge(self.kotak)
        self.upstox_ws = UpstoxFeedBridge(self.upstox)
        self._session_store: Optional[Any] = None
        self._last_synced_upstox_ts: Optional[str] = None
        self._last_synced_kotak_ts: Optional[str] = None
        self.session_sync_status: Dict[str, Dict[str, Any]] = {}

    def attach_session_store(self, ledger: Any) -> None:
        self._session_store = ledger
        self.sync_shared_sessions()

    def persist_upstox_session(self) -> None:
        if self._session_store is None or not self.upstox.access_token:
            return
        try:
            self._session_store.save_shared_broker_session(
                "upstox",
                {"access_token": self.upstox.access_token},
            )
            self.session_sync_status["upstox"] = {
                "status": "PERSISTED",
                "error": None,
                "checked_at": datetime.now(IST).isoformat(),
            }
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            self.session_sync_status["upstox"] = {
                "status": "PERSIST_ERROR",
                "error": err,
                "checked_at": datetime.now(IST).isoformat(),
            }
            log.error("Could not persist shared Upstox session: %s", err)

    def persist_kotak_session(self) -> None:
        if self._session_store is None or not (self.kotak.session_active or self.kotak.consumer_key):
            return
        try:
            cfg = getattr(self.kotak.client, "configuration", None) if self.kotak.client is not None else None
            cfg_state: Dict[str, str] = {}
            if cfg is not None:
                for attr in ("edit_token", "edit_sid", "view_token", "sid", "base_url", "server_id", "data_center"):
                    val = getattr(cfg, attr, None)
                    if isinstance(val, str) and val:
                        cfg_state[attr] = val
            self._session_store.save_shared_broker_session(
                "kotak",
                {
                    "consumer_key": self.kotak.consumer_key,
                    "session_active": bool(self.kotak.session_active),
                    "rest_ready": bool(self.kotak.rest_ready),
                    "last_login_at": self.kotak.last_login_at,
                    "cfg": cfg_state,
                },
            )
            self.session_sync_status["kotak"] = {
                "status": "PERSISTED",
                "error": None,
                "checked_at": datetime.now(IST).isoformat(),
            }
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            self.session_sync_status["kotak"] = {
                "status": "PERSIST_ERROR",
                "error": err,
                "checked_at": datetime.now(IST).isoformat(),
            }
            log.error("Could not persist shared Kotak session: %s", err)

    def sync_shared_sessions(self) -> None:
        if self._session_store is None:
            return
        now_iso = datetime.now(IST).isoformat()
        try:
            up = self._session_store.load_shared_broker_session("upstox")
            up_err = (getattr(self._session_store, "last_session_errors", {}) or {}).get("upstox")
            if up_err:
                self.session_sync_status["upstox"] = {"status": "DECRYPT_ERROR", "error": up_err, "checked_at": now_iso}
                log.error("Upstox shared session sync failed: %s", up_err)
            elif isinstance(up, dict) and up.get("access_token"):
                ts = str(up.get("saved_at") or "")
                if ts and ts != self._last_synced_upstox_ts and up["access_token"] != self.upstox.access_token:
                    self.upstox.set_access_token(str(up["access_token"]))
                    self._last_synced_upstox_ts = ts
                self.session_sync_status["upstox"] = {"status": "SYNCED", "error": None, "saved_at": ts or None, "checked_at": now_iso}
            else:
                self.session_sync_status["upstox"] = {"status": "NOT_FOUND", "error": None, "checked_at": now_iso}
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            self.session_sync_status["upstox"] = {"status": "ERROR", "error": err, "checked_at": now_iso}
            log.error("Upstox shared session sync error: %s", err)
        try:
            kt = self._session_store.load_shared_broker_session("kotak")
            kt_err = (getattr(self._session_store, "last_session_errors", {}) or {}).get("kotak")
            if kt_err:
                self.session_sync_status["kotak"] = {"status": "DECRYPT_ERROR", "error": kt_err, "checked_at": now_iso}
                log.error("Kotak shared session sync failed: %s", kt_err)
            elif isinstance(kt, dict) and kt.get("consumer_key"):
                ts = str(kt.get("saved_at") or "")
                if ts and ts != self._last_synced_kotak_ts:
                    if not self.kotak.consumer_key:
                        self.kotak.consumer_key = str(kt["consumer_key"])
                    if kt.get("session_active"):
                        if self.kotak.client is None:
                            self.kotak._ensure_rest_client()
                        cfg = getattr(self.kotak.client, "configuration", None) if self.kotak.client is not None else None
                        if cfg is not None and isinstance(kt.get("cfg"), dict):
                            for attr, val in kt["cfg"].items():
                                try:
                                    setattr(cfg, attr, val)
                                except Exception:
                                    pass
                        self.kotak.session_active = True
                        self.kotak.rest_ready = True
                        self.kotak.last_login_at = kt.get("last_login_at") or self.kotak.last_login_at
                    self._last_synced_kotak_ts = ts
                self.session_sync_status["kotak"] = {
                    "status": "SYNCED",
                    "error": None,
                    "session_active": bool(kt.get("session_active")),
                    "saved_at": ts or None,
                    "checked_at": now_iso,
                }
            else:
                self.session_sync_status["kotak"] = {"status": "NOT_FOUND", "error": None, "checked_at": now_iso}
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            self.session_sync_status["kotak"] = {"status": "ERROR", "error": err, "checked_at": now_iso}
            log.error("Kotak shared session sync error: %s", err)

    def attach_instrument_master(self, instrument_master: Any) -> None:
        self.set_instrument_master(instrument_master)

    def set_instrument_master(self, instrument_master: Any) -> None:
        self.instrument_master = instrument_master
        self.kotak.set_instrument_master(instrument_master)
        self.upstox.set_instrument_master(instrument_master)

    def _any_broker_configured_or_healthy(self) -> bool:
        return (
            self.kotak.is_configured()
            or self.kotak.is_healthy()
            or self.upstox.is_configured()
            or self.upstox.is_healthy()
        )

    def get_active_universe(
        self,
        exchange: Optional[str] = None,
        instrument_types: Optional[List[str]] = None,
        sector: Optional[str] = None,
        market_cap_tier: Optional[str] = None,
        has_fno_only: bool = False,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> List[str]:
        if self.instrument_master is not None and self.instrument_master.has_instruments():
            rows = self.instrument_master.get_scan_universe(
                exchange=exchange,
                instrument_types=instrument_types,
                sector=sector,
                market_cap_tier=market_cap_tier,
                has_fno_only=has_fno_only,
                limit=limit,
                offset=offset,
            )
            return [r["trading_symbol"] for r in rows]
        return []

    def get_option_underlyings(self, limit: Optional[int] = None, offset: int = 0) -> List[str]:
        """Underlyings with live option contracts, according to the synced instrument master."""
        if self.instrument_master is None:
            return []
        return self.instrument_master.get_option_underlyings(limit=limit, offset=offset)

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

    def get_quote(self, symbol: str, allow_demo_preview: bool = False, now_ist: Optional[datetime] = None) -> MarketDataRecord:
        sym = symbol.upper()
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        cached_candidates: List[MarketDataRecord] = []
        invalid_seen = False

        # 1. Try Primary: Kotak Neo (2FA or consumer-key-only REST)
        if self.kotak.is_healthy() or self.kotak._ensure_rest_client() or sym in self.kotak._cache:
            rec = self.kotak.get_quote(sym)
            check_now = (now_ist or datetime.now(IST)).astimezone(IST)
            if rec.executable_at(sym, check_now, 15):
                v = self.validator.validate_quote(rec, check_now, check_duplicate=False)
                if v.valid:
                    self.active_provider = self.kotak.provider_name()
                    self.active_data_status = rec.status.value
                    self.last_successful_update_at = (rec.last_updated_at or rec.received_timestamp).isoformat()
                    return rec
                log.warning("Kotak quote rejected by MarketDataValidator for %s: %s", sym, "; ".join(v.reasons))
            if rec.status in (DataStatus.CACHED, DataStatus.LIVE, DataStatus.DELAYED) and math.isfinite(rec.ltp) and rec.ltp > 0:
                if (check_now - rec.exchange_timestamp).total_seconds() <= 300:
                    cached_candidates.append(
                        MarketDataRecord(
                            symbol=sym, ltp=rec.ltp, source=rec.source,
                            exchange_timestamp=rec.exchange_timestamp, received_timestamp=check_now,
                            status=DataStatus.CACHED, bid=rec.bid, ask=rec.ask, volume=rec.volume,
                            bid_qty=rec.bid_qty, ask_qty=rec.ask_qty, depth_bids=rec.depth_bids,
                            depth_asks=rec.depth_asks, last_updated_at=rec.last_updated_at or rec.received_timestamp,
                            change_pct=rec.change_pct, ohlc=rec.ohlc, high_52w=rec.high_52w, low_52w=rec.low_52w,
                        )
                    )
            if rec.status == DataStatus.INVALID:
                invalid_seen = True
            elif self.kotak.is_healthy():
                self._record_failover(
                    self.kotak.provider_name(),
                    self.upstox.provider_name(),
                    self.kotak.last_error or "Kotak quote unavailable",
                )

        # 2. Try Secondary: Upstox
        if self.upstox.is_healthy() or sym in self.upstox._cache:
            rec = self.upstox.get_quote(sym)
            check_now = (now_ist or datetime.now(IST)).astimezone(IST)
            if rec.executable_at(sym, check_now, 15):
                v = self.validator.validate_quote(rec, check_now, check_duplicate=False)
                if v.valid:
                    self.active_provider = self.upstox.provider_name()
                    self.active_data_status = rec.status.value
                    self.last_successful_update_at = (rec.last_updated_at or rec.received_timestamp).isoformat()
                    return rec
                log.warning("Upstox quote rejected by MarketDataValidator for %s: %s", sym, "; ".join(v.reasons))
            if rec.status in (DataStatus.CACHED, DataStatus.LIVE, DataStatus.DELAYED) and math.isfinite(rec.ltp) and rec.ltp > 0:
                if (now - rec.exchange_timestamp).total_seconds() <= 300:
                    cached_candidates.append(
                        MarketDataRecord(
                            symbol=sym, ltp=rec.ltp, source=rec.source,
                            exchange_timestamp=rec.exchange_timestamp, received_timestamp=now,
                            status=DataStatus.CACHED, bid=rec.bid, ask=rec.ask, volume=rec.volume,
                            bid_qty=rec.bid_qty, ask_qty=rec.ask_qty, depth_bids=rec.depth_bids,
                            depth_asks=rec.depth_asks, last_updated_at=rec.last_updated_at or rec.received_timestamp,
                            change_pct=rec.change_pct, ohlc=rec.ohlc, high_52w=rec.high_52w, low_52w=rec.low_52w,
                        )
                    )
            if rec.status == DataStatus.INVALID:
                invalid_seen = True
            elif self.upstox.is_healthy():
                self._record_failover(
                    self.upstox.provider_name(),
                    "CACHED" if cached_candidates else "UNAVAILABLE",
                    self.upstox.last_error or "Upstox quote unavailable",
                )

        # 3. Preserve real CACHED data rather than silently replacing with sample data
        if cached_candidates:
            newest = max(cached_candidates, key=lambda r: r.last_updated_at or r.exchange_timestamp)
            self.active_provider = newest.source
            self.active_data_status = DataStatus.CACHED.value
            if newest.last_updated_at:
                self.last_successful_update_at = newest.last_updated_at.isoformat()
            return newest

        now = datetime.now(IST)
        if invalid_seen and self.instrument_master is not None and self.instrument_master.has_instruments():
            return MarketDataRecord(sym, 0.0, "INSTRUMENT_MASTER", now, now, DataStatus.INVALID)

        # 4. Missing broker data must NEVER silently become sample data when a broker is configured/healthy
        if allow_demo_preview and not self._any_broker_configured_or_healthy():
            demo_rec = self.demo.get_quote(sym)
            demo_rec.exchange_timestamp = now
            demo_rec.received_timestamp = now
            self.active_provider = self.demo.provider_name()
            self.active_data_status = "DEMO_SAMPLE"
            return demo_rec

        self.active_provider = "NONE" if not self._any_broker_configured_or_healthy() else self.active_provider
        self.active_data_status = DataStatus.UNAVAILABLE.value
        return MarketDataRecord(sym, 0.0, "UNAVAILABLE", now, now, DataStatus.UNAVAILABLE)

    def get_quotes(self, symbols: Optional[List[str]] = None, allow_demo_preview: bool = False) -> Dict[str, MarketDataRecord]:
        syms = symbols if symbols is not None else self.get_active_universe()
        if not syms and allow_demo_preview and not self._any_broker_configured_or_healthy():
            syms = list(CORE_BENCHMARK_SYMBOLS)
        return self.get_quotes_batch(syms, allow_demo_preview=allow_demo_preview)

    def get_quotes_batch(
        self,
        symbols: List[str],
        allow_demo_preview: bool = False,
        batch_size: int = 50,
        now_ist: Optional[datetime] = None,
    ) -> Dict[str, MarketDataRecord]:
        """Efficient batch quote retrieval across Kotak Neo -> Upstox -> CACHED -> UNAVAILABLE."""
        if not symbols:
            return {}
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        norm_syms = [s.strip().upper() for s in symbols if s and s.strip()]
        results: Dict[str, MarketDataRecord] = {}
        answered: Dict[str, MarketDataRecord] = {}
        remaining = list(dict.fromkeys(norm_syms))

        if self.kotak.is_healthy() or self.kotak._ensure_rest_client():
            k_res = self.kotak.get_quotes_batch(remaining, batch_size=batch_size)
            next_rem: List[str] = []
            for sym in remaining:
                rec = k_res.get(sym)
                if rec and rec.executable_at(sym, now, 15) and self.validator.validate_quote(rec, now, check_duplicate=False).valid:
                    results[sym] = rec
                    self.active_provider = self.kotak.provider_name()
                    self.active_data_status = rec.status.value
                    self.last_successful_update_at = (rec.last_updated_at or rec.received_timestamp).isoformat()
                else:
                    if rec and rec.status in (DataStatus.CACHED, DataStatus.LIVE, DataStatus.DELAYED) and math.isfinite(rec.ltp) and rec.ltp > 0 and (now - rec.exchange_timestamp).total_seconds() <= 300:
                        results[sym] = MarketDataRecord(
                            symbol=sym, ltp=rec.ltp, source=rec.source,
                            exchange_timestamp=rec.exchange_timestamp, received_timestamp=now,
                            status=DataStatus.CACHED, bid=rec.bid, ask=rec.ask, volume=rec.volume,
                            bid_qty=rec.bid_qty, ask_qty=rec.ask_qty, depth_bids=rec.depth_bids,
                            depth_asks=rec.depth_asks, last_updated_at=rec.last_updated_at or rec.received_timestamp,
                            change_pct=rec.change_pct, ohlc=rec.ohlc, high_52w=rec.high_52w, low_52w=rec.low_52w,
                        )
                    elif rec and rec.status != DataStatus.UNAVAILABLE:
                        answered[sym] = rec
                    next_rem.append(sym)
            remaining = next_rem

        if remaining and self.upstox.is_healthy():
            u_res = self.upstox.get_quotes_batch(remaining, batch_size=max(batch_size, 100))
            next_rem = []
            for sym in remaining:
                rec = u_res.get(sym)
                if rec and rec.executable_at(sym, now, 15) and self.validator.validate_quote(rec, now, check_duplicate=False).valid:
                    results[sym] = rec
                    self.active_provider = self.upstox.provider_name()
                    self.active_data_status = rec.status.value
                    self.last_successful_update_at = (rec.last_updated_at or rec.received_timestamp).isoformat()
                else:
                    if rec and rec.status in (DataStatus.CACHED, DataStatus.LIVE, DataStatus.DELAYED) and math.isfinite(rec.ltp) and rec.ltp > 0 and (now - rec.exchange_timestamp).total_seconds() <= 300 and sym not in results:
                        results[sym] = MarketDataRecord(
                            symbol=sym, ltp=rec.ltp, source=rec.source,
                            exchange_timestamp=rec.exchange_timestamp, received_timestamp=now,
                            status=DataStatus.CACHED, bid=rec.bid, ask=rec.ask, volume=rec.volume,
                            bid_qty=rec.bid_qty, ask_qty=rec.ask_qty, depth_bids=rec.depth_bids,
                            depth_asks=rec.depth_asks, last_updated_at=rec.last_updated_at or rec.received_timestamp,
                            change_pct=rec.change_pct, ohlc=rec.ohlc, high_52w=rec.high_52w, low_52w=rec.low_52w,
                        )
                    next_rem.append(sym)
            remaining = next_rem

        retries = BATCH_RETRY_LIMIT  # callers list benchmarks and open positions first
        for sym in remaining:
            existing = results.get(sym)
            if existing and existing.status in (DataStatus.LIVE, DataStatus.DELAYED):
                continue
            if not existing and sym in answered:
                # The broker answered with an old trade or an unknown symbol; asking again cannot change that.
                status = DataStatus.INVALID if answered[sym].status == DataStatus.INVALID else DataStatus.UNAVAILABLE
                results[sym] = MarketDataRecord(sym, 0.0, "UNAVAILABLE", now, now, status)
                continue
            if retries <= 0 and not allow_demo_preview:
                results.setdefault(sym, MarketDataRecord(sym, 0.0, "UNAVAILABLE", now, now, DataStatus.UNAVAILABLE))
                continue
            retries -= 1
            fresh = self.get_quote(sym, allow_demo_preview=allow_demo_preview)
            if fresh.status in (DataStatus.LIVE, DataStatus.DELAYED) or not existing:
                results[sym] = fresh

        return results

    def get_historical_candles(self, symbol: str, interval: str = "15m", days: int = 30, allow_demo_preview: bool = False) -> Dict[str, Any]:
        sym = symbol.upper()
        cache_key = f"{sym}:{interval}:{days}"
        now = datetime.now(IST)
        recent = self.get_recent_candles(sym, interval, days)
        if recent:
            return recent
        outdated: Optional[Dict[str, Any]] = None
        for provider, provider_interval in ((self.kotak, interval), (self.upstox, UPSTOX_INTERVALS.get(interval))):
            if provider_interval is None or not (
                provider.is_healthy() or (provider is self.kotak and self.kotak._ensure_rest_client())
            ):
                continue
            candles = provider.get_historical_candles(sym, interval=provider_interval, days=days)
            if not candles:
                continue
            c_val = MarketDataValidator.validate_candles(candles)
            if not c_val["valid"]:
                log.warning("Rejected invalid candles from %s for %s: %s", provider.provider_name(), sym, "; ".join(c_val["errors"]))
                continue
            current = self._bars_are_current(candles, interval, now)
            res = {
                "symbol": sym,
                "interval": interval,
                "data_status": "LIVE" if current else "CACHED",
                "provider": provider.provider_name(),
                "last_updated_at": now.isoformat(),
                "candles": candles,
            }
            if current:
                self._remember_candles(cache_key, res)
                return res
            outdated = outdated or res
        if outdated:
            self._remember_candles(cache_key, outdated)
            return outdated

        if cache_key in self._hist_cache:
            cached = dict(self._hist_cache[cache_key])
            cached["data_status"] = "CACHED"
            return cached

        if allow_demo_preview and not self._any_broker_configured_or_healthy():
            base_price = self.demo.DEMO_PRICES.get(sym, 1500.0)
            step_minutes = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "1d": 1440}.get(interval, 15)
            candles = []
            price = base_price * 0.96
            for i in range(60):
                ts = (now - timedelta(minutes=(60 - i) * step_minutes)).isoformat()
                wave = math.sin(i / 4.5) * (base_price * 0.004) + (base_price * 0.0006)
                o = round(price, 2)
                c = round(price + wave, 2)
                h = round(max(o, c) * 1.0025, 2)
                low_px = round(min(o, c) * 0.9975, 2)
                vol = int(12000 + (i % 7) * 4500)
                candles.append({"ts": ts, "open": o, "high": h, "low": low_px, "close": c, "volume": vol})
                price = c
            return {
                "symbol": sym,
                "interval": interval,
                "data_status": "DEMO_SAMPLE",
                "provider": "DEMO_MODE_SIMULATOR",
                "last_updated_at": now.isoformat(),
                "candles": candles,
            }

        return {
            "symbol": sym,
            "interval": interval,
            "data_status": "UNAVAILABLE",
            "provider": "NONE",
            "last_updated_at": None,
            "candles": [],
        }

    def get_recent_candles(self, symbol: str, interval: str = "15m", days: int = 30) -> Optional[Dict[str, Any]]:
        """Candles fetched during the bar that is still open, with that bar brought up to date from the last quote."""
        cache_key = f"{symbol.upper()}:{interval}:{days}"
        cached = self._hist_cache.get(cache_key)
        seconds = CANDLE_REUSE_SECONDS.get(interval)
        if not cached or not seconds:
            return None
        now = datetime.now(IST)
        fetched_at = datetime.fromisoformat(cached["last_updated_at"])
        if fetched_at.timestamp() // seconds != now.timestamp() // seconds:
            return None
        if cached["data_status"] != "LIVE":
            return dict(cached)
        candles = cached["candles"]
        quote = self._last_quote(symbol)
        volume_then = self._day_volume_at_fetch.get(cache_key)
        if quote and quote.received_timestamp > fetched_at and volume_then is not None and self._is_open_bar(candles[-1], interval, now):
            bar = candles[-1]
            candles = [*candles[:-1], {
                **bar,
                "close": quote.ltp,
                "high": max(bar["high"], quote.ltp),
                "low": min(bar["low"], quote.ltp),
                "volume": bar["volume"] + max(0, quote.volume - volume_then),
            }]
        return {**cached, "data_status": "DELAYED", "candles": candles}

    def _last_quote(self, symbol: str) -> Optional[MarketDataRecord]:
        return self.kotak._cache.get(symbol.upper()) or self.upstox._cache.get(symbol.upper())

    @staticmethod
    def _is_open_bar(bar: Dict[str, Any], interval: str, now: datetime) -> bool:
        try:
            start = datetime.fromisoformat(str(bar["ts"]))
        except ValueError:
            return False
        start = start if start.tzinfo else start.replace(tzinfo=IST)
        if interval == "1d":
            return start.astimezone(IST).date() == now.date()
        return start <= now < start + timedelta(seconds=CANDLE_REUSE_SECONDS[interval])

    @staticmethod
    def _bars_are_current(candles: List[Dict[str, Any]], interval: str, now: datetime) -> bool:
        """Whether the last bar is as recent as it can be. Some feeds leave out the running session, and
        indicators built on yesterday's bars must not pass as live."""
        last_day = str(candles[-1].get("ts"))[:10]
        if interval == "1d":
            return last_day >= (now - timedelta(days=5)).date().isoformat()
        opened = now.replace(hour=9, minute=15, second=0, microsecond=0)
        first_bars_due = opened + timedelta(seconds=max(1800, 2 * CANDLE_REUSE_SECONDS.get(interval, 900)))
        if not first_bars_due <= now < opened + timedelta(hours=6, minutes=15) or not is_nse_trading_day(now)[0]:
            return last_day >= (now - timedelta(days=5)).date().isoformat()
        return last_day == now.date().isoformat()

    def _remember_candles(self, cache_key: str, res: Dict[str, Any]) -> None:
        self._hist_cache.pop(cache_key, None)
        self._hist_cache[cache_key] = res
        quote = self._last_quote(cache_key.split(":")[0])
        if quote:
            self._day_volume_at_fetch[cache_key] = quote.volume
        while len(self._hist_cache) > CANDLE_CACHE_SIZE:
            oldest = next(iter(self._hist_cache))
            self._hist_cache.pop(oldest, None)
            self._day_volume_at_fetch.pop(oldest, None)

    def get_candles_within(
        self, symbols: List[str], seconds: float, interval: str = "15m", days: int = 10
    ) -> Dict[str, Dict[str, Any]]:
        """Candles for as many symbols as fit the time budget, so an API request answers before the app gives up."""
        found = {sym: self.get_recent_candles(sym, interval, days) for sym in symbols}
        deadline = time.monotonic() + seconds
        for sym in symbols:
            if found[sym] is None and time.monotonic() < deadline:
                found[sym] = self.get_historical_candles(sym, interval=interval, days=days)
        return {sym: candles for sym, candles in found.items() if candles is not None}

    def _normalize_live_chain(self, sym: str, provider_name: str, raw: Any, expiry: Optional[str]) -> Dict[str, Any]:
        now = datetime.now(IST)
        chain = raw.get("chain", raw.get("data", [])) if isinstance(raw, dict) else raw
        spot = float(raw.get("spot") or 0.0) if isinstance(raw, dict) else 0.0
        if not isinstance(chain, list) or not chain:
            raise ValueError("Empty option chain")
        spot = spot or float(chain[0].get("spot") or 0)
        if spot <= 0:
            q = self.get_quote(sym, allow_demo_preview=False)
            if q.executable_at(sym, datetime.now(IST), 15):
                spot = q.ltp
        first = chain[0] if isinstance(chain, list) and chain else {}
        resolved_expiry = (raw.get("expiry") if isinstance(raw, dict) else None) or first.get("expiry") or expiry
        lot_size = (raw.get("lot_size") if isinstance(raw, dict) else None) or first.get("lot_size")
        if not lot_size and self.instrument_master is not None and self.instrument_master.has_instruments():
            lot_size = self.instrument_master.get_lot_size(sym)
        raw_status = str(raw.get("data_status") or "").upper() if isinstance(raw, dict) else ""
        raw_ts = (
            (raw.get("exchange_timestamp") or raw.get("timestamp") or raw.get("last_updated_at"))
            if isinstance(raw, dict)
            else None
        ) or first.get("timestamp") or first.get("last_update_time")
        derived_status = "DELAYED"
        if raw_status in ("DELAYED", "CACHED"):
            derived_status = raw_status
        elif raw_ts:
            try:
                parsed_ts = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
                if parsed_ts.tzinfo is None:
                    parsed_ts = parsed_ts.replace(tzinfo=IST)
                age_sec = (now - parsed_ts.astimezone(IST)).total_seconds()
                if 0 <= age_sec <= 15.0:
                    derived_status = "LIVE"
                elif age_sec <= 300.0:
                    derived_status = "DELAYED"
                else:
                    derived_status = "CACHED"
            except ValueError:
                derived_status = "DELAYED"
        elif raw_status == "LIVE":
            derived_status = "LIVE"
        res: Dict[str, Any] = {
            "symbol": sym,
            "data_status": derived_status,
            "provider": provider_name,
            "last_updated_at": now.isoformat(),
            "chain": chain,
        }
        expiry_dt = _parse_expiry_date(resolved_expiry) if resolved_expiry else None
        if resolved_expiry and (expiry_dt is None or expiry_dt < now.date()):
            raise ValueError(f"Invalid or expired option-chain expiry: {resolved_expiry}")
        if spot > 0 and expiry_dt is not None:
            T = max(1, (expiry_dt - now.date()).days) / 365.0
            for row in chain:
                if not isinstance(row, dict):
                    continue
                strike = float(row.get("strike") or 0.0)
                if strike <= 0:
                    continue
                for side_key in ("ce", "pe"):
                    ltp = float(row.get(f"{side_key}_ltp") or 0.0)
                    iv_val = row.get(f"{side_key}_iv")
                    if iv_val is None and ltp > 0:
                        iv_val = implied_volatility(ltp, spot, strike, T, 0.07, side_key.upper())
                        if iv_val is not None:
                            row[f"{side_key}_iv"] = iv_val
                    if isinstance(iv_val, (int, float)) and 0.5 <= float(iv_val) <= 300.0 and f"{side_key}_greeks" not in row:
                        row[f"{side_key}_greeks"] = black_scholes_greeks(
                            spot, strike, T, 0.07, float(iv_val) / 100.0, side_key.upper()
                        )
        if spot > 0:
            res["spot"] = spot
        if resolved_expiry:
            res["expiry"] = resolved_expiry
        if lot_size:
            res["lot_size"] = lot_size
        return res

    def get_expiries(self, symbol: str = "NIFTY") -> Dict[str, Any]:
        sym = symbol.upper()
        now = datetime.now(IST)
        if self.kotak.is_healthy() or self.kotak._ensure_rest_client():
            exps = self.kotak.get_expiries(sym)
            if exps:
                return {
                    "symbol": sym,
                    "expiries": exps,
                    "data_status": "LIVE",
                    "provider": self.kotak.provider_name(),
                    "last_updated_at": now.isoformat(),
                }
        if self.instrument_master is not None and self.instrument_master.has_instruments():
            db_exp = self.instrument_master.get_expiries(sym)
            if db_exp:
                return {
                    "symbol": sym,
                    "expiries": db_exp,
                    "data_status": "CACHED",
                    "provider": "INSTRUMENT_MASTER",
                    "last_updated_at": now.isoformat(),
                }
        return {
            "symbol": sym,
            "expiries": [],
            "data_status": "UNAVAILABLE",
            "provider": "NONE",
            "last_updated_at": None,
        }

    def get_option_chain(self, symbol: str = "NIFTY", expiry: Optional[str] = None, allow_demo_preview: bool = False) -> Dict[str, Any]:
        sym = symbol.upper()
        key = f"{sym}:{expiry or 'nearest'}"
        for provider in (self.kotak, self.upstox):
            if not provider.is_healthy() and not (isinstance(provider, KotakNeoMarketDataProvider) and provider._ensure_rest_client()):
                continue
            try:
                if isinstance(provider, KotakNeoMarketDataProvider):
                    raw = provider.get_option_chain(sym, expiry=expiry)
                else:
                    raw = provider.get_option_chain(sym, expiry_date=expiry)
                if not raw:
                    continue
                if isinstance(raw, dict) and raw.get("data_status", "LIVE") not in ("LIVE", "DELAYED"):
                    continue
                res = self._normalize_live_chain(sym, provider.provider_name(), raw, expiry)
                if not res["chain"] or (expiry and res.get("expiry") != expiry):
                    continue
                if res.get("data_status") not in ("LIVE", "DELAYED"):
                    continue
                self._oc_cache[key] = res
                return res
            except Exception as exc:
                self._record_failover(provider.provider_name(), "NEXT", type(exc).__name__)

        if key in self._oc_cache:
            cached = dict(self._oc_cache[key])
            cached["data_status"] = "CACHED"
            return cached

        if allow_demo_preview and not self._any_broker_configured_or_healthy():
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

        return {"symbol": sym, "spot": 0.0, "data_status": "UNAVAILABLE", "provider": "NONE", "chain": []}

    def _safe_instrument_stats(self) -> Optional[Dict[str, Any]]:
        if self.instrument_master is None:
            return None
        try:
            return self.instrument_master.get_stats()
        except Exception:
            return {"error": "unavailable"}

    def start_live_stream(self, symbols: List[str]) -> str:
        """Start WebSocket market-data streaming (Kotak SFeed primary, Upstox V3 Feed backup)."""
        if self.kotak.is_ws_ready():
            if self.upstox_ws.is_running():
                self.upstox_ws.stop()
            if self.kotak_ws.start(symbols):
                return self.kotak.provider_name()
        if self.upstox.is_healthy():
            if self.kotak_ws.is_running():
                self.kotak_ws.stop()
            if self.upstox_ws.start(symbols):
                return self.upstox.provider_name()
        return "NONE"

    def stop_live_stream(self) -> None:
        self.kotak_ws.stop()
        self.upstox_ws.stop()

    def reconcile_quote(self, symbol: str = "NIFTY") -> Optional[Dict[str, Any]]:
        """Compare primary (Kotak Neo) vs backup (Upstox) quotes when both providers are healthy."""
        if not ((self.kotak.is_healthy() or self.kotak._ensure_rest_client()) and self.upstox.is_healthy()):
            return None
        sym = symbol.strip().upper()
        primary = self.kotak.get_quote(sym)
        backup = self.upstox.get_quote(sym)
        return MarketDataValidator.reconcile_providers(primary, backup)

    def get_status(self) -> Dict[str, Any]:
        return {
            "active_provider": self.active_provider,
            "data_status": self.active_data_status,
            "last_successful_update_at": self.last_successful_update_at,
            "kotak_neo": {
                "configured": self.kotak.is_configured(),
                "session_active": self.kotak.session_active,
                "rest_ready": getattr(self.kotak, "rest_ready", False),
                "ws_ready": self.kotak.is_ws_ready() if hasattr(self.kotak, "is_ws_ready") else self.kotak.session_active,
                "ws_stream": self.kotak_ws.status(),
                "healthy": self.kotak.is_healthy(),
                "last_login_at": self.kotak.last_login_at,
                "last_error": self.kotak.last_error,
            },
            "upstox": {
                "configured": self.upstox.is_configured(),
                "ws_stream": self.upstox_ws.status(),
                "healthy": self.upstox.is_healthy(),
                "last_error": self.upstox.last_error,
            },
            "instrument_master": self._safe_instrument_stats(),
            "session_sync": self.session_sync_status,
            "failover_events": self.failover_events[-10:],
        }
