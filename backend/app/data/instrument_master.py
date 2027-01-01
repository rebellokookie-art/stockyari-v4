"""Dynamic NSE & BSE Instrument Master Service.

Primary source: Kotak Neo scrip_master(exchange_segment=...)
Backup source: Upstox public/authenticated instrument master (NSE.json.gz, BSE.json.gz)

Supports:
- Automated download, parsing, validation, deduplication, and incremental DB upsert
- All listed NSE & BSE equities, ETFs, indices, and F&O contracts (futures & options)
- Dynamic F&O contract, expiry, strike, and lot-size discovery (never assuming every stock has F&O)
- Universal search by company name and trading symbol with pagination
- Newly listed discovery & delisted/inactive marking
- NSE/BSE ISIN cross-exchange mapping
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import logging
import math
import threading
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import and_, case, func, insert, or_, text, update
from sqlalchemy.orm import Session, aliased

from app.data.rate_limiter import TokenBucketRateLimiter
from app.db.models import InstrumentModel, InstrumentSyncLogModel

IST = ZoneInfo("Asia/Kolkata")
log = logging.getLogger("stockyari.data.instrument_master")

USER_AGENT = "Mozilla/5.0 (compatible; Google-Agent; +https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"

UPSTOX_INSTRUMENT_URLS: Dict[str, str] = {
    "NSE": "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz",
    "BSE": "https://assets.upstox.com/market-quote/instruments/exchange/BSE.json.gz",
}

CORE_INDEX_ALIASES: Dict[str, str] = {
    "NIFTY 50": "NIFTY",
    "NIFTY50": "NIFTY",
    "NIFTY": "NIFTY",
    "NIFTY BANK": "BANKNIFTY",
    "BANKNIFTY": "BANKNIFTY",
    "INDIA VIX": "INDIAVIX",
    "INDIAVIX": "INDIAVIX",
    "NIFTY FIN SERVICE": "FINNIFTY",
    "FINNIFTY": "FINNIFTY",
    "NIFTY MID SELECT": "MIDCPNIFTY",
    "MIDCPNIFTY": "MIDCPNIFTY",
    "SENSEX": "SENSEX",
    "BSE SENSEX": "SENSEX",
    "BANKEX": "BANKEX",
    "BSE BANKEX": "BANKEX",
}

VALID_NSE_EQ_SERIES = {"EQ", "BE", "SM", "ST", "BZ", "ETF"}
VALID_BSE_EQ_SERIES = {"EQ", "A", "B", "T", "X", "XT", "M", "MT", "Z", "P", "ETF", "IF", "F"}
DEBT_SERIES_PREFIXES = ("SG", "GS", "TB", "GB", "IV", "RR", "IT", "D1", "E1", "W1")

# NSE-origin files also carry expiries as seconds since 1 January 1980 IST instead of 1970 UTC.
NSE_1980_EPOCH_OFFSET = 315_513_000

INGEST_BATCH_SIZE = 5000
SEGMENTS = ("nse_cm", "nse_fo", "bse_cm", "bse_fo")


def _now_ist() -> datetime:
    return datetime.now(IST)


def _normalize_expiry(raw: Any) -> Optional[str]:
    if raw is None or raw == "" or str(raw).strip() in ("0", "-1", "NA", "None"):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        if val <= 0:
            return None
        sec = val / 1000.0 if val > 1e11 else val
        return datetime.fromtimestamp(sec, tz=IST).strftime("%Y-%m-%d")
    s = str(raw).strip()
    if s.isdigit():
        val = float(s)
        if val <= 0:
            return None
        sec = val / 1000.0 if val > 1e11 else val
        return datetime.fromtimestamp(sec, tz=IST).strftime("%Y-%m-%d")
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%d %b %Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _kotak_expiry(row: Dict[str, Any]) -> Any:
    """Expiry of a Kotak scrip-master row, preferring the readable column that current files add."""
    readable = row.get("readableExpiryDate")
    if _normalize_expiry(readable):
        return readable
    raw = row.get("pExpiryDate") or row.get("lExpiryDate") or row.get("expiry")
    if raw is None:
        return None
    try:
        epoch = float(raw)
    except (TypeError, ValueError):
        return raw
    # The file lists live contracts only, so a date years in the past means the 1980 epoch.
    if 0 < epoch < (_now_ist() - timedelta(days=4 * 365)).timestamp():
        epoch += NSE_1980_EPOCH_OFFSET
    return epoch


def _divided(raw: Any, divisor: float) -> Any:
    try:
        return float(raw) / divisor
    except (TypeError, ValueError):
        return raw


def _classify_cash_type(
    series: str, isin: str, trading_symbol: str, company_name: str, raw_type: str = "", exchange: str = ""
) -> Optional[str]:
    ser = (series or raw_type or "").strip().upper()
    sym = (trading_symbol or "").strip().upper()
    name_u = (company_name or "").strip().upper()
    isin_u = (isin or "").strip().upper()

    if ser in ("INDEX", "IDX"):
        return "INDEX"
    if ser in DEBT_SERIES_PREFIXES:
        return None
    if isin_u.startswith(("IN00", "IN1", "IN2", "IN3")):
        # Sovereign/State govt bonds & T-bills
        return None
    if isin_u.startswith("INE") and len(isin_u) == 12 and isin_u[7:9] != "01":
        # ISIN security type 01 is equity shares; debentures, warrants, rights and units use other codes.
        return None
    if ser == "ETF" or isin_u.startswith("INF") or (
        "ETF" in name_u or sym.endswith("BEES") or sym.endswith("IETF") or sym.endswith("ETF")
    ):
        if ser in ("", "EQ", "ETF", "A", "B", "T", "X", "XT", "M", "MT", "IF", "F"):
            return "ETF"
    if exchange == "NSE" and ser and ser not in VALID_NSE_EQ_SERIES:
        # Block-deal, institutional and other special windows repeat a stock under a separate token.
        return None
    if ser in VALID_NSE_EQ_SERIES or ser in VALID_BSE_EQ_SERIES:
        return "EQUITY"
    if isin_u.startswith("INE") and not ser.startswith(("N", "Y", "Z")):
        return "EQUITY"
    return None


def _normalize_symbol_for_index(raw_sym: str, name: str) -> str:
    s_u = (raw_sym or "").strip().upper()
    n_u = (name or "").strip().upper()
    if s_u in CORE_INDEX_ALIASES:
        return CORE_INDEX_ALIASES[s_u]
    if n_u in CORE_INDEX_ALIASES:
        return CORE_INDEX_ALIASES[n_u]
    return s_u


def _build_uid(
    exchange: str,
    instrument_type: str,
    trading_symbol: str,
    underlying_symbol: str,
    expiry: Optional[str],
    strike: Optional[float],
    option_type: Optional[str],
) -> str:
    ex = exchange.upper()
    it = instrument_type.upper()
    if it in ("FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK"):
        strike_str = f"{strike:g}" if strike is not None and strike > 0 else "0"
        opt = (option_type or "XX").upper()
        exp = expiry or "NA"
        und = underlying_symbol.upper()
        return f"{ex}:{it}:{und}:{exp}:{strike_str}:{opt}"
    return f"{ex}:{it}:{trading_symbol.upper()}"


class InstrumentMasterService:
    """Manages dynamic NSE & BSE instrument database with Kotak Neo primary and Upstox backup."""

    def __init__(
        self,
        session_factory: Any,
        kotak_provider: Optional[Any] = None,
        upstox_provider: Optional[Any] = None,
        http_client: Optional[httpx.Client] = None,
        kotak_limiter: Optional[TokenBucketRateLimiter] = None,
        upstox_limiter: Optional[TokenBucketRateLimiter] = None,
    ):
        self.SessionLocal = session_factory
        self._lock = threading.RLock()
        self.kotak = kotak_provider
        self.upstox = upstox_provider
        self._http = http_client or httpx.Client(
            timeout=20.0, headers={"User-Agent": USER_AGENT}, follow_redirects=True
        )
        self.kotak_limiter = kotak_limiter or TokenBucketRateLimiter(rate_per_sec=6.0, burst=10)
        self.upstox_limiter = upstox_limiter or TokenBucketRateLimiter(rate_per_sec=8.0, burst=12)

    # ------------------------------------------------------------------
    # Validation & Normalization
    # ------------------------------------------------------------------
    @staticmethod
    def validate_and_normalize(raw: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], bool, str]:
        exchange = str(raw.get("exchange") or "").strip().upper()
        if exchange not in ("NSE", "BSE"):
            return None, False, f"Unsupported exchange: {exchange}"

        inst_type = str(raw.get("instrument_type") or "").strip().upper()
        valid_types = {"EQUITY", "ETF", "INDEX", "FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK"}
        if inst_type not in valid_types:
            return None, False, f"Invalid instrument_type: {inst_type}"

        trading_symbol = str(raw.get("trading_symbol") or "").strip().upper()
        if not trading_symbol:
            return None, False, "Missing trading_symbol"

        underlying = str(raw.get("underlying_symbol") or trading_symbol).strip().upper()
        company_name = str(raw.get("company_name") or trading_symbol).strip()
        if not company_name:
            company_name = trading_symbol

        try:
            lot_size = int(float(raw.get("lot_size") or 1))
        except (TypeError, ValueError):
            return None, False, "Invalid lot_size"
        if lot_size < 1:
            return None, False, f"Non-positive lot_size: {lot_size}"

        try:
            tick_size = float(raw.get("tick_size") or 0.05)
        except (TypeError, ValueError):
            return None, False, "Invalid tick_size"
        if tick_size <= 0:
            return None, False, f"Non-positive tick_size: {tick_size}"

        expiry = _normalize_expiry(raw.get("expiry"))
        strike_raw = raw.get("strike")
        strike: Optional[float] = None
        if strike_raw is not None and str(strike_raw).strip() != "":
            try:
                strike = float(strike_raw)
            except (TypeError, ValueError):
                return None, False, f"Invalid strike: {strike_raw}"

        option_type = str(raw.get("option_type") or "").strip().upper() or None

        if inst_type in ("FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK"):
            if not expiry:
                return None, False, f"Missing expiry for F&O {trading_symbol}"
            if not underlying:
                return None, False, f"Missing underlying for F&O {trading_symbol}"
            if inst_type in ("OPTIDX", "OPTSTK"):
                if strike is None or strike <= 0:
                    return None, False, f"Invalid option strike for {trading_symbol}"
                if option_type not in ("CE", "PE"):
                    return None, False, f"Invalid option_type {option_type} for {trading_symbol}"
            else:
                option_type = "XX"
                strike = None

        seg = str(raw.get("exchange_segment") or "").strip().lower()
        if not seg:
            if inst_type in ("FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK"):
                seg = "nse_fo" if exchange == "NSE" else "bse_fo"
            else:
                seg = "nse_cm" if exchange == "NSE" else "bse_cm"

        uid = _build_uid(exchange, inst_type, trading_symbol, underlying, expiry, strike, option_type)
        normalized = {
            "instrument_uid": uid,
            "exchange": exchange,
            "exchange_segment": seg,
            "instrument_type": inst_type,
            "series": str(raw.get("series") or "").strip().upper()[:16],
            "trading_symbol": trading_symbol[:64],
            "underlying_symbol": underlying[:64],
            "company_name": company_name[:256],
            "isin": (str(raw.get("isin")).strip().upper()[:32] if raw.get("isin") else None),
            "kotak_token": (str(raw.get("kotak_token")).strip()[:64] if raw.get("kotak_token") else None),
            "kotak_segment": (str(raw.get("kotak_segment") or seg).strip().lower()[:16]),
            "upstox_instrument_key": (
                str(raw.get("upstox_instrument_key")).strip()[:64]
                if raw.get("upstox_instrument_key")
                else None
            ),
            "exchange_token": (str(raw.get("exchange_token")).strip()[:64] if raw.get("exchange_token") else None),
            "sector": (str(raw.get("sector")).strip()[:64] if raw.get("sector") else None),
            "market_cap_tier": str(raw.get("market_cap_tier") or "UNKNOWN").strip().upper()[:16],
            "expiry": expiry,
            "strike": strike,
            "option_type": option_type,
            "lot_size": lot_size,
            "tick_size": round(tick_size, 4),
            "source_provider": str(raw.get("source_provider") or "UNKNOWN").strip().upper()[:32],
        }
        return normalized, True, "ok"

    # ------------------------------------------------------------------
    # Parsers: Kotak Neo CSV & Upstox JSON
    # ------------------------------------------------------------------
    @staticmethod
    def parse_kotak_csv_rows(rows: Iterable[Dict[str, Any]], exchange_segment: str) -> List[Dict[str, Any]]:
        seg_l = exchange_segment.strip().lower()
        exchange = "BSE" if seg_l.startswith("bse") else "NSE"
        is_fo = seg_l.endswith("_fo")
        parsed: List[Dict[str, Any]] = []

        for r in rows:
            # Strip whitespace from keys if CSV header had spaces
            row = {str(k).strip(): v for k, v in r.items() if k is not None}
            token = str(row.get("pSymbol") or row.get("instrument_token") or "").strip()
            trd_sym = str(row.get("pTrdSymbol") or row.get("trading_symbol") or "").strip()
            name = str(row.get("pDesc") or row.get("pSymbolName") or row.get("company_name") or trd_sym).strip()
            raw_inst = str(row.get("pInstType") or row.get("instrument_type") or "").strip().upper()
            series = str(row.get("pGroup") or row.get("pSeries") or raw_inst or "").strip().upper()
            isin = str(row.get("pISIN") or row.get("isin") or "").strip().upper() or None
            lot_raw = row.get("lLotSize") or row.get("iLotSize") or row.get("lot_size") or 1
            # The official file names its strike column "dStrikePrice;" and quotes strikes and ticks in paise.
            in_paise = "dStrikePrice;" in row
            tick_raw = _divided(row.get("dTickSize") or row.get("tick_size") or 0.05, 100 if in_paise else 1)

            if is_fo:
                opt_type = str(row.get("pOptionType") or row.get("option_type") or "").strip().upper()
                und = str(row.get("pSymbolName") or row.get("underlying_symbol") or "").strip().upper()
                und = _normalize_symbol_for_index(und, und)
                expiry = _kotak_expiry(row)
                strike_raw = _divided(row["dStrikePrice;"], 100) if in_paise else row.get("dStrikePrice") or row.get("strike")
                if raw_inst in ("FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK"):
                    inst_type = raw_inst
                elif opt_type in ("CE", "PE"):
                    inst_type = "OPTIDX" if und in ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX", "BANKEX") else "OPTSTK"
                else:
                    inst_type = "FUTIDX" if und in ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX", "BANKEX") else "FUTSTK"
                parsed.append({
                    "exchange": exchange,
                    "exchange_segment": seg_l,
                    "instrument_type": inst_type,
                    "series": opt_type if opt_type in ("CE", "PE") else "FUT",
                    "trading_symbol": trd_sym,
                    "underlying_symbol": und or trd_sym,
                    "company_name": name or und or trd_sym,
                    "isin": isin,
                    "kotak_token": token,
                    "kotak_segment": seg_l,
                    "exchange_token": token,
                    "expiry": expiry,
                    "strike": strike_raw,
                    "option_type": opt_type or "XX",
                    "lot_size": lot_raw,
                    "tick_size": tick_raw if float(tick_raw or 0) > 0 else 0.05,
                    "source_provider": "KOTAK_NEO_API",
                })
            else:
                if raw_inst in ("INDEX", "IDX") or series in ("INDEX", "IDX") or trd_sym.upper() in CORE_INDEX_ALIASES:
                    inst_type = "INDEX"
                    norm_sym = _normalize_symbol_for_index(trd_sym, str(row.get("pSymbolName") or name))
                else:
                    norm_sym = trd_sym.upper()
                    if exchange == "NSE" and series and norm_sym.endswith(f"-{series}"):
                        norm_sym = norm_sym[: -len(series) - 1]  # RELIANCE-EQ -> RELIANCE
                    resolved_type = _classify_cash_type(series, str(isin or ""), norm_sym, name, raw_inst, exchange)
                    if not resolved_type:
                        continue
                    inst_type = resolved_type
                parsed.append({
                    "exchange": exchange,
                    "exchange_segment": seg_l,
                    "instrument_type": inst_type,
                    "series": series or ("INDEX" if inst_type == "INDEX" else "EQ"),
                    "trading_symbol": norm_sym,
                    "underlying_symbol": norm_sym,
                    "company_name": name or norm_sym,
                    "isin": isin,
                    "kotak_token": token or norm_sym,
                    "kotak_segment": seg_l,
                    "exchange_token": token,
                    "lot_size": lot_raw or 1,
                    "tick_size": tick_raw if float(tick_raw or 0) > 0 else 0.05,
                    "sector": row.get("sector"),
                    "market_cap_tier": row.get("market_cap_tier") or "UNKNOWN",
                    "source_provider": "KOTAK_NEO_API",
                })
        # Ingestion keeps the first row per symbol, so the regular EQ market must come first.
        parsed.sort(key=lambda r: r["series"] != "EQ")
        return parsed

    @staticmethod
    def parse_upstox_records(records: Iterable[Dict[str, Any]], target_segments: Optional[Set[str]] = None) -> List[Dict[str, Any]]:
        parsed: List[Dict[str, Any]] = []
        for row in records:
            seg = str(row.get("segment") or "").strip().upper()
            if target_segments and seg not in target_segments:
                continue
            if seg not in ("NSE_EQ", "NSE_INDEX", "NSE_FO", "BSE_EQ", "BSE_INDEX", "BSE_FO"):
                continue

            exchange = "BSE" if seg.startswith("BSE") else "NSE"
            raw_type = str(row.get("instrument_type") or "").strip().upper()
            trd_sym = str(row.get("trading_symbol") or row.get("tradingsymbol") or "").strip()
            name = str(row.get("name") or trd_sym).strip()
            isin = str(row.get("isin") or "").strip().upper() or None
            upstox_key = str(row.get("instrument_key") or "").strip()
            exch_token = str(row.get("exchange_token") or "").strip() or None
            lot_raw = row.get("lot_size") or 1
            tick_raw = row.get("tick_size") or 0.05
            # Upstox tick_size in JSON is typically in paise (e.g., 5.0 for ₹0.05 or 1.0 for ₹0.01) or rupees; normalize to rupees
            try:
                tick_val = float(tick_raw) if tick_raw is not None else 0.05
                if not math.isfinite(tick_val) or tick_val <= 0:
                    tick_val = 0.05
                elif tick_val >= 1.0:
                    tick_val = round(tick_val / 100.0, 4)
            except (TypeError, ValueError):
                tick_val = 0.05

            if seg in ("NSE_INDEX", "BSE_INDEX"):
                norm_sym = _normalize_symbol_for_index(trd_sym, name)
                parsed.append({
                    "exchange": exchange,
                    "exchange_segment": "nse_cm" if exchange == "NSE" else "bse_cm",
                    "instrument_type": "INDEX",
                    "series": "INDEX",
                    "trading_symbol": norm_sym,
                    "underlying_symbol": norm_sym,
                    "company_name": name or norm_sym,
                    "isin": isin,
                    "upstox_instrument_key": upstox_key,
                    "exchange_token": exch_token,
                    "lot_size": 1,
                    "tick_size": tick_val,
                    "source_provider": "UPSTOX_API",
                })
            elif seg in ("NSE_EQ", "BSE_EQ"):
                inst_type = _classify_cash_type(raw_type, isin or "", trd_sym, name, raw_type, exchange)
                if not inst_type:
                    continue
                parsed.append({
                    "exchange": exchange,
                    "exchange_segment": "nse_cm" if exchange == "NSE" else "bse_cm",
                    "instrument_type": inst_type,
                    "series": raw_type or "EQ",
                    "trading_symbol": trd_sym.upper(),
                    "underlying_symbol": trd_sym.upper(),
                    "company_name": name or trd_sym.upper(),
                    "isin": isin,
                    "upstox_instrument_key": upstox_key,
                    "exchange_token": exch_token,
                    "lot_size": lot_raw or 1,
                    "tick_size": tick_val,
                    "sector": row.get("sector"),
                    "market_cap_tier": row.get("market_cap_tier") or "UNKNOWN",
                    "source_provider": "UPSTOX_API",
                })
            elif seg in ("NSE_FO", "BSE_FO"):
                und = str(row.get("underlying_symbol") or row.get("asset_symbol") or name or "").strip().upper()
                und = _normalize_symbol_for_index(und, und)
                asset_type = str(row.get("asset_type") or "").strip().upper()
                is_idx = asset_type == "INDEX" or und in ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX", "BANKEX")
                if raw_type == "FUT":
                    inst_type = "FUTIDX" if is_idx else "FUTSTK"
                    opt_type = "XX"
                elif raw_type in ("CE", "PE"):
                    inst_type = "OPTIDX" if is_idx else "OPTSTK"
                    opt_type = raw_type
                else:
                    continue
                parsed.append({
                    "exchange": exchange,
                    "exchange_segment": "nse_fo" if exchange == "NSE" else "bse_fo",
                    "instrument_type": inst_type,
                    "series": raw_type,
                    "trading_symbol": trd_sym.upper(),
                    "underlying_symbol": und,
                    "company_name": name or und,
                    "isin": isin,
                    "upstox_instrument_key": upstox_key,
                    "exchange_token": exch_token,
                    "expiry": row.get("expiry"),
                    "strike": row.get("strike_price") or row.get("strike"),
                    "option_type": opt_type,
                    "lot_size": lot_raw or 1,
                    "tick_size": tick_val,
                    "source_provider": "UPSTOX_API",
                })
        return parsed

    # ------------------------------------------------------------------
    # Incremental DB Sync + Deduplication + F&O Flag Refresh
    # ------------------------------------------------------------------
    @staticmethod
    def _upsert_batch(
        session: Session, batch: Dict[str, Dict[str, Any]], provider: str, now_iso: str, newly_listed: bool
    ) -> Tuple[int, int]:
        """Write one batch of normalized records; returns (inserted, updated)."""
        uids = list(batch)
        existing: Dict[str, InstrumentModel] = {}
        for idx in range(0, len(uids), 500):
            chunk = uids[idx : idx + 500]
            for row in session.query(InstrumentModel).filter(InstrumentModel.instrument_uid.in_(chunk)):
                existing[row.instrument_uid] = row

        inserts: List[Dict[str, Any]] = []
        updates: List[Dict[str, Any]] = []
        unchanged: List[str] = []
        for uid, norm in batch.items():
            norm["source_provider"] = provider
            existing_row = existing.get(uid)
            if existing_row is None:
                inserts.append({
                    **norm,
                    "has_fno": False,
                    "is_active": True,
                    "is_newly_listed": newly_listed,
                    "is_valid": True,
                    "first_seen_at": now_iso,
                    "last_seen_at": now_iso,
                    "delisted_at": None,
                    "updated_at": now_iso,
                })
                continue
            # Never erase an identifier that only the other provider supplies.
            for field in ("isin", "kotak_token", "upstox_instrument_key", "exchange_token", "sector"):
                norm[field] = norm[field] or getattr(existing_row, field)
            if norm["market_cap_tier"] == "UNKNOWN":
                norm["market_cap_tier"] = existing_row.market_cap_tier
            if existing_row.is_active and existing_row.is_valid and all(getattr(existing_row, k) == v for k, v in norm.items()):
                unchanged.append(uid)
            else:
                updates.append({
                    **norm,
                    "is_active": True,
                    "is_valid": True,
                    "delisted_at": None,
                    "last_seen_at": now_iso,
                    "updated_at": now_iso,
                })

        updated = len(existing)
        session.expunge_all()
        if inserts:
            session.execute(insert(InstrumentModel), inserts)
        if updates:
            session.execute(update(InstrumentModel), updates)
        for idx in range(0, len(unchanged), 500):
            session.query(InstrumentModel).filter(
                InstrumentModel.instrument_uid.in_(unchanged[idx : idx + 500])
            ).update({InstrumentModel.last_seen_at: now_iso}, synchronize_session=False)
        session.commit()
        return len(inserts), updated

    def ingest_segment_records(
        self,
        raw_records: List[Dict[str, Any]],
        exchange_segment: str,
        provider: str,
        mark_missing_delisted: bool = False,
        now_ist: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Upsert one segment. Works in batches because an F&O file has about 100,000 contracts."""
        now = (now_ist or _now_ist()).astimezone(IST)
        now_iso = now.isoformat()
        # Older multi-agent callers used (records, provider, segment).
        if exchange_segment in ("KOTAK_NEO_API", "UPSTOX_API"):
            provider, exchange_segment = exchange_segment, provider
        seg_l = exchange_segment.strip().lower()

        invalid_skipped = dedup_count = inserted = updated = delisted = 0
        seen_uids: Set[str] = set()
        seen_tokens: Set[str] = set()
        batch: Dict[str, Dict[str, Any]] = {}
        error_message = ""

        with self.SessionLocal() as session:
            had_prior_records = (
                session.query(InstrumentModel.instrument_uid).filter(InstrumentModel.exchange_segment == seg_l).first()
                is not None
            )
            for raw in raw_records:
                norm, ok, _reason = self.validate_and_normalize(raw)
                if not ok or norm is None or norm["exchange_segment"] != seg_l:
                    invalid_skipped += 1
                    continue
                uid = norm["instrument_uid"]
                if uid in seen_uids:
                    dedup_count += 1
                    first = batch.get(uid) or {}
                    for field in ("isin", "kotak_token", "upstox_instrument_key", "exchange_token", "sector"):
                        if first and not first.get(field):
                            first[field] = norm[field]
                    continue
                if len(batch) >= INGEST_BATCH_SIZE:
                    counts = self._upsert_batch(session, batch, provider, now_iso, had_prior_records)
                    inserted, updated = inserted + counts[0], updated + counts[1]
                    batch = {}
                seen_uids.add(uid)
                if norm["exchange_token"]:
                    seen_tokens.add(norm["exchange_token"])
                batch[uid] = norm
            if batch:
                counts = self._upsert_batch(session, batch, provider, now_iso, had_prior_records)
                inserted, updated = inserted + counts[0], updated + counts[1]

            if raw_records and not seen_uids:
                # Log the failed attempt so status endpoints cannot keep showing an earlier SUCCESS.
                error_message = "All rows rejected by normalization; existing catalog preserved."
            else:
                replaced: List[str] = []
                unseen: List[str] = []
                active_rows = session.query(
                    InstrumentModel.instrument_uid,
                    InstrumentModel.series,
                    InstrumentModel.trading_symbol,
                    InstrumentModel.exchange_token,
                ).filter(InstrumentModel.exchange_segment == seg_l, InstrumentModel.is_active == True)  # noqa: E712
                for uid, series, symbol, token in active_rows.yield_per(INGEST_BATCH_SIZE):
                    if uid in seen_uids:
                        continue
                    # This snapshot replaces two kinds of name: renamed tickers, which keep their exchange token,
                    # and NSE rows that releases before V5 stored under the broker's suffixed name (RELIANCE-EQ).
                    suffixed = seg_l == "nse_cm" and series and symbol.endswith(f"-{series}")
                    (replaced if suffixed or token in seen_tokens else unseen).append(uid)

                # Provider snapshots may be truncated by rate limits or partial downloads, so other unseen
                # instruments are delisted only when the caller asks for it and the snapshot looks complete.
                snapshot_complete = invalid_skipped == 0 and len(seen_uids) >= 0.95 * (updated + len(unseen))
                if mark_missing_delisted and seen_uids and snapshot_complete:
                    replaced.extend(unseen)
                for idx in range(0, len(replaced), 500):
                    session.query(InstrumentModel).filter(
                        InstrumentModel.instrument_uid.in_(replaced[idx : idx + 500])
                    ).update(
                        {
                            InstrumentModel.is_active: False,
                            InstrumentModel.delisted_at: now_iso,
                            InstrumentModel.updated_at: now_iso,
                        },
                        synchronize_session=False,
                    )
                delisted = len(replaced)

            status = "FAILED" if error_message else "SUCCESS"
            newly_listed = inserted if had_prior_records else 0
            session.add(
                InstrumentSyncLogModel(
                    provider=provider,
                    exchange_segment=seg_l,
                    status=status,
                    total_parsed=len(raw_records),
                    inserted_count=inserted,
                    updated_count=updated,
                    newly_listed_count=newly_listed,
                    delisted_count=delisted,
                    invalid_skipped_count=invalid_skipped,
                    deduplicated_count=dedup_count,
                    error=error_message,
                    synced_at=now_iso,
                )
            )
            session.commit()

        result = {
            "status": status,
            "provider": provider,
            "exchange_segment": seg_l,
            "total_parsed": len(raw_records),
            "inserted": inserted,
            "updated": updated,
            "newly_listed": newly_listed,
            "delisted": delisted,
            "invalid_skipped": invalid_skipped,
            "deduplicated": dedup_count,
            "synced_at": now_iso,
        }
        if error_message:
            result["error"] = error_message
        return result

    def refresh_fno_flags(self, now_ist: Optional[datetime] = None) -> int:
        """Dynamically mark has_fno=True ONLY on cash/index instruments with active non-expired F&O contracts."""
        today_str = (now_ist or _now_ist()).astimezone(IST).strftime("%Y-%m-%d")
        with self.SessionLocal() as session:
            active_fno_pairs = {
                (row[0], row[1])
                for row in session.query(InstrumentModel.exchange, InstrumentModel.underlying_symbol)
                .filter(
                    InstrumentModel.is_active == True,  # noqa: E712
                    InstrumentModel.is_valid == True,  # noqa: E712
                    InstrumentModel.instrument_type.in_(["FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK"]),
                    or_(InstrumentModel.expiry.is_(None), InstrumentModel.expiry >= today_str),
                )
                .distinct()
                .all()
            }
            session.query(InstrumentModel).update({InstrumentModel.has_fno: False}, synchronize_session=False)
            if active_fno_pairs:
                by_exch: Dict[str, List[str]] = {}
                for exch, u_sym in active_fno_pairs:
                    by_exch.setdefault(exch, []).append(u_sym)
                for exch, syms in by_exch.items():
                    for idx in range(0, len(syms), 500):
                        chunk = syms[idx : idx + 500]
                        session.query(InstrumentModel).filter(
                            InstrumentModel.exchange == exch,
                            InstrumentModel.underlying_symbol.in_(chunk),
                            InstrumentModel.instrument_type.in_(["EQ", "EQUITY", "IDX", "INDEX", "ETF"]),
                            InstrumentModel.is_active == True,  # noqa: E712
                        ).update({InstrumentModel.has_fno: True}, synchronize_session=False)
            session.commit()
            return len(active_fno_pairs)

    # ------------------------------------------------------------------
    # Download & Sync from Kotak Neo (Primary) + Upstox (Backup)
    # ------------------------------------------------------------------
    def _fetch_kotak_segment(self, exchange_segment: str) -> Optional[List[Dict[str, Any]]]:
        if self.kotak is None:
            return None
        ensure_fn = getattr(self.kotak, '_ensure_rest_client', None)
        if not self.kotak.is_healthy() and not (callable(ensure_fn) and ensure_fn()):
            return None
        if not self.kotak_limiter.acquire(timeout=5.0):
            raise RuntimeError("Kotak Neo rate limit reached while fetching scrip master.")
        raw = self.kotak.get_scrip_master(exchange_segment=exchange_segment)
        if not raw:
            return None

        # Handle URL list / dict / raw CSV text / list of dicts
        urls: List[str] = []
        if isinstance(raw, dict):
            paths = raw.get("filesPaths") or raw.get("data", {}).get("filesPaths") or []
            if isinstance(paths, list):
                urls = [str(u) for u in paths if str(u).startswith("http")]
            elif isinstance(raw.get("data"), list):
                return self.parse_kotak_csv_rows(raw["data"], exchange_segment)
        elif isinstance(raw, list):
            if raw and isinstance(raw[0], dict):
                return self.parse_kotak_csv_rows(raw, exchange_segment)
            urls = [str(u) for u in raw if str(u).startswith("http")]
        elif isinstance(raw, str):
            if raw.strip().startswith("http"):
                urls = [raw.strip()]
            else:
                reader = csv.DictReader(io.StringIO(raw))
                return self.parse_kotak_csv_rows(reader, exchange_segment)

        if not urls:
            return None

        all_rows: List[Dict[str, Any]] = []
        for url in urls:
            if not self.kotak_limiter.acquire(timeout=5.0):
                raise RuntimeError("Kotak Neo rate limit reached during multi-file segment download.")
            resp = self._http.get(url)
            resp.raise_for_status()
            reader = csv.DictReader(resp.text.splitlines())
            all_rows.extend(self.parse_kotak_csv_rows(reader, exchange_segment))
        return all_rows

    def _fetch_upstox_exchange_data(self, exchange: str) -> List[Dict[str, Any]]:
        ex = exchange.upper()
        url = UPSTOX_INSTRUMENT_URLS.get(ex)
        if not url:
            return []
        if not self.upstox_limiter.acquire(timeout=5.0):
            raise RuntimeError("Upstox rate limit reached while fetching instrument master.")
        resp = self._http.get(url)
        resp.raise_for_status()
        content = resp.content
        if url.endswith(".gz") or content[:2] == b"\x1f\x8b":
            content = gzip.decompress(content)
        payload = json.loads(content.decode("utf-8"))
        return payload if isinstance(payload, list) else []

    def sync_all(
        self,
        segments: Optional[List[str]] = None,
        prefer_provider: str = "KOTAK",
        now_ist: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        target_segments = segments or list(SEGMENTS)
        results: List[Dict[str, Any]] = []
        upstox_cache: Dict[str, List[Dict[str, Any]]] = {}
        now = (now_ist or _now_ist()).astimezone(IST)

        # Grouped by exchange so that only one backup catalogue is held in memory at a time.
        for seg in sorted(target_segments, key=lambda name: name.strip().lower().startswith("bse")):
            seg_l = seg.strip().lower()
            ex = "BSE" if seg_l.startswith("bse") else "NSE"
            parsed_rows: Optional[List[Dict[str, Any]]] = None
            used_provider = ""

            # 1. Primary: Kotak Neo
            if prefer_provider.upper() == "KOTAK":
                try:
                    parsed_rows = self._fetch_kotak_segment(seg_l)
                    if parsed_rows:
                        used_provider = "KOTAK_NEO_API"
                except Exception as exc:
                    log.warning("Kotak scrip_master failed for %s: %s", seg_l, exc)

            # 2. Backup: Upstox
            if not parsed_rows:
                try:
                    if ex not in upstox_cache:
                        upstox_cache = {ex: self._fetch_upstox_exchange_data(ex)}
                    seg_map = {
                        "nse_cm": {"NSE_EQ", "NSE_INDEX"},
                        "nse_fo": {"NSE_FO"},
                        "bse_cm": {"BSE_EQ", "BSE_INDEX"},
                        "bse_fo": {"BSE_FO"},
                    }
                    parsed_rows = self.parse_upstox_records(upstox_cache[ex], target_segments=seg_map.get(seg_l))
                    if parsed_rows:
                        used_provider = "UPSTOX_API"
                except Exception as exc:
                    log.warning("Upstox backup instrument sync failed for %s: %s", seg_l, exc)
                    with self.SessionLocal() as session:
                        session.add(
                            InstrumentSyncLogModel(
                                provider="UPSTOX_API",
                                exchange_segment=seg_l,
                                status="FAILED",
                                error=str(exc),
                                synced_at=now.isoformat(),
                            )
                        )
                        session.commit()
                    results.append({"status": "FAILED", "exchange_segment": seg_l, "error": str(exc)})
                    continue

            if parsed_rows:
                res = self.ingest_segment_records(parsed_rows, seg_l, used_provider, now_ist=now)
                results.append(res)
            else:
                results.append({"status": "SKIPPED", "exchange_segment": seg_l, "reason": "No records returned"})

        fno_underlyings = self.refresh_fno_flags(now_ist=now)
        with self.SessionLocal() as session:
            # Without fresh statistics SQLite scans the whole table for every symbol lookup.
            session.execute(text("ANALYZE instruments"))
            session.commit()
        return {
            "synced_at": now.isoformat(),
            "segments": results,
            "fno_underlyings_count": fno_underlyings,
            "stats": self.get_stats(),
        }

    # ------------------------------------------------------------------
    # Query, Search, Cross-Exchange & Dynamic F&O Discovery
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_dict(row: InstrumentModel) -> Dict[str, Any]:
        return {
            "instrument_uid": row.instrument_uid,
            "exchange": row.exchange,
            "exchange_segment": row.exchange_segment,
            "instrument_type": row.instrument_type,
            "series": row.series,
            "trading_symbol": row.trading_symbol,
            "underlying_symbol": row.underlying_symbol,
            "company_name": row.company_name,
            "isin": row.isin,
            "kotak_token": row.kotak_token,
            "kotak_segment": row.kotak_segment,
            "upstox_instrument_key": row.upstox_instrument_key,
            "exchange_token": row.exchange_token,
            "sector": row.sector,
            "market_cap_tier": row.market_cap_tier,
            "expiry": row.expiry,
            "strike": row.strike,
            "option_type": row.option_type,
            "lot_size": row.lot_size,
            "tick_size": row.tick_size,
            "has_fno": bool(row.has_fno),
            "is_active": bool(row.is_active),
            "is_newly_listed": bool(row.is_newly_listed),
            "is_valid": bool(row.is_valid),
            "source_provider": row.source_provider,
            "first_seen_at": row.first_seen_at,
            "last_seen_at": row.last_seen_at,
            "delisted_at": row.delisted_at,
        }

    def segments_not_synced_since(self, since: datetime) -> List[str]:
        """Segments without a successful sync at or after `since`."""
        with self.SessionLocal() as session:
            done = {
                row[0]
                for row in session.query(InstrumentSyncLogModel.exchange_segment).filter(
                    InstrumentSyncLogModel.status == "SUCCESS",
                    InstrumentSyncLogModel.synced_at >= since.astimezone(IST).isoformat(),
                )
            }
        return [segment for segment in SEGMENTS if segment not in done]

    def has_instruments(self) -> bool:
        with self._lock:
            with self.SessionLocal() as session:
                return session.query(InstrumentModel.instrument_uid).filter(InstrumentModel.is_active == True).first() is not None  # noqa: E712

    def get_instrument(self, symbol: str, exchange: Optional[str] = None) -> Optional[Dict[str, Any]]:
        sym = symbol.strip().upper()
        with self._lock:
            with self.SessionLocal() as session:
                q = session.query(InstrumentModel).filter(
                    InstrumentModel.is_active == True,  # noqa: E712
                    InstrumentModel.is_valid == True,  # noqa: E712
                    InstrumentModel.trading_symbol == sym,
                )
                if exchange:
                    q = q.filter(InstrumentModel.exchange == exchange.strip().upper())
                # Prefer NSE over BSE, and EQUITY/ETF/INDEX over F&O when looking up by symbol
                rows = q.all()
                if not rows and sym.endswith("-EQ"):
                    # Broker-style name, also carried by positions opened before V5.
                    return self.get_instrument(sym[:-3], exchange=exchange)
                if not rows:
                    return None
                rows.sort(
                    key=lambda r: (
                        0 if r.exchange == "NSE" else 1,
                        0 if r.instrument_type in ("EQUITY", "ETF", "INDEX") else 1,
                    )
                )
                return self._row_to_dict(rows[0])

    def get_cross_exchange_mapping(self, symbol_or_isin: str) -> List[Dict[str, Any]]:
        key = symbol_or_isin.strip().upper()
        with self.SessionLocal() as session:
            matched = (
                session.query(InstrumentModel)
                .filter(
                    InstrumentModel.is_active == True,  # noqa: E712
                    InstrumentModel.instrument_type.in_(["EQUITY", "ETF", "INDEX"]),
                    or_(InstrumentModel.trading_symbol == key, InstrumentModel.isin == key),
                )
                .all()
            )
            isins = {r.isin for r in matched if r.isin}
            if isins:
                matched = (
                    session.query(InstrumentModel)
                    .filter(
                        InstrumentModel.is_active == True,  # noqa: E712
                        InstrumentModel.instrument_type.in_(["EQUITY", "ETF", "INDEX"]),
                        or_(InstrumentModel.trading_symbol == key, InstrumentModel.isin.in_(list(isins))),
                    )
                    .all()
                )
            return [self._row_to_dict(r) for r in matched]

    def resolve_for_kotak(self, symbol: str, exchange: Optional[str] = None) -> Optional[Dict[str, Any]]:
        inst = self.get_instrument(symbol, exchange=exchange)
        if not inst:
            return None
        # Kotak quotes indices by name ("Nifty IT"), never by another provider's numeric token.
        fallback = inst["company_name"] if inst["instrument_type"] == "INDEX" else inst.get("exchange_token")
        token = inst.get("kotak_token") or fallback or inst["trading_symbol"]
        return {
            "exchange_segment": inst["kotak_segment"] or inst["exchange_segment"],
            "instrument_token": token,
            "is_valid": bool(inst["is_active"] and inst["is_valid"]),
            "instrument": inst,
        }

    def resolve_for_upstox(self, symbol: str, exchange: Optional[str] = None) -> Optional[Dict[str, Any]]:
        inst = self.get_instrument(symbol, exchange=exchange)
        if not inst:
            return None
        key = inst.get("upstox_instrument_key")
        if not key and inst.get("isin"):
            seg = "NSE_EQ" if inst["exchange"] == "NSE" else "BSE_EQ"
            key = f"{seg}|{inst['isin']}"
        if not key:
            return None
        return {
            "instrument_key": key,
            "is_valid": bool(inst["is_active"] and inst["is_valid"]),
            "instrument": inst,
        }

    def search(
        self,
        query: str = "",
        exchange: Optional[str] = None,
        instrument_type: Optional[str] = None,
        sector: Optional[str] = None,
        has_fno: Optional[bool] = None,
        active_only: bool = True,
        page: int = 1,
        page_size: int = 25,
    ) -> Dict[str, Any]:
        page = max(1, int(page))
        page_size = max(1, min(200, int(page_size)))
        q_str = query.strip()

        with self.SessionLocal() as session:
            stmt = session.query(InstrumentModel).filter(InstrumentModel.is_valid == True)  # noqa: E712
            if active_only:
                stmt = stmt.filter(InstrumentModel.is_active == True)  # noqa: E712
            if exchange:
                stmt = stmt.filter(InstrumentModel.exchange == exchange.strip().upper())
            if instrument_type:
                kind = instrument_type.strip().upper()
                kinds = ["FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK"] if kind == "FO" else [kind]
                stmt = stmt.filter(InstrumentModel.instrument_type.in_(kinds))
            if sector:
                stmt = stmt.filter(func.lower(InstrumentModel.sector) == sector.strip().lower())
            if has_fno is not None:
                stmt = stmt.filter(InstrumentModel.has_fno == bool(has_fno))

            if q_str:
                q_upper = q_str.upper()
                like_pat = f"%{q_upper}%"
                stmt = stmt.filter(
                    or_(
                        func.upper(InstrumentModel.trading_symbol).like(like_pat),
                        func.upper(InstrumentModel.company_name).like(like_pat),
                        func.upper(InstrumentModel.isin).like(like_pat),
                    )
                )
                rank_expr = case(
                    (func.upper(InstrumentModel.trading_symbol) == q_upper, 0),
                    (func.upper(InstrumentModel.trading_symbol).like(f"{q_upper}%"), 1),
                    (func.upper(InstrumentModel.company_name).like(f"{q_upper}%"), 2),
                    else_=3,
                )
                stmt = stmt.order_by(rank_expr, InstrumentModel.exchange.desc(), InstrumentModel.trading_symbol.asc())
            else:
                stmt = stmt.order_by(InstrumentModel.exchange.desc(), InstrumentModel.trading_symbol.asc())

            total = stmt.count()
            rows = stmt.offset((page - 1) * page_size).limit(page_size).all()
            return {
                "items": [self._row_to_dict(r) for r in rows],
                "total": total,
                "page": page,
                "page_size": page_size,
                "total_pages": max(1, (total + page_size - 1) // page_size),
            }

    def get_scan_universe(
        self,
        exchange: Optional[str] = None,
        instrument_types: Optional[List[str]] = None,
        sector: Optional[str] = None,
        market_cap_tier: Optional[str] = None,
        has_fno_only: bool = False,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        types = [t.upper() for t in instrument_types] if instrument_types else ["EQUITY", "ETF"]
        with self.SessionLocal() as session:
            stmt = session.query(InstrumentModel).filter(
                InstrumentModel.is_active == True,  # noqa: E712
                InstrumentModel.is_valid == True,  # noqa: E712
                InstrumentModel.instrument_type.in_(types),
            )
            if exchange:
                stmt = stmt.filter(InstrumentModel.exchange == exchange.strip().upper())
            else:
                # Symbols resolve to NSE first, so a dual-listed company is scanned once, through NSE.
                nse = aliased(InstrumentModel)
                nse_listing = session.query(nse.instrument_uid).filter(
                    nse.exchange == "NSE",
                    nse.is_active == True,  # noqa: E712
                    nse.is_valid == True,  # noqa: E712
                    nse.instrument_type.in_(types),
                    or_(
                        nse.trading_symbol == InstrumentModel.trading_symbol,
                        and_(nse.isin.isnot(None), nse.isin == InstrumentModel.isin),
                    ),
                )
                stmt = stmt.filter(or_(InstrumentModel.exchange == "NSE", ~nse_listing.exists()))
            if sector:
                stmt = stmt.filter(func.lower(InstrumentModel.sector) == sector.strip().lower())
            if market_cap_tier:
                stmt = stmt.filter(InstrumentModel.market_cap_tier == market_cap_tier.strip().upper())
            if has_fno_only:
                stmt = stmt.filter(InstrumentModel.has_fno == True)  # noqa: E712
            stmt = stmt.order_by(
                InstrumentModel.has_fno.desc(),
                InstrumentModel.exchange.desc(),  # NSE before BSE-only listings
                InstrumentModel.trading_symbol.asc(),
            )
            if offset > 0:
                stmt = stmt.offset(offset)
            if limit is not None and limit > 0:
                stmt = stmt.limit(limit)
            return [self._row_to_dict(r) for r in stmt.all()]

    def get_fno_contracts(
        self,
        underlying: str,
        exchange: Optional[str] = None,
        expiry: Optional[str] = None,
        instrument_type: Optional[str] = None,
        option_type: Optional[str] = None,
        active_only: bool = True,
    ) -> List[Dict[str, Any]]:
        und = underlying.strip().upper()
        today_str = _now_ist().strftime("%Y-%m-%d")
        with self.SessionLocal() as session:
            stmt = session.query(InstrumentModel).filter(
                InstrumentModel.underlying_symbol == und,
                InstrumentModel.is_valid == True,  # noqa: E712
                InstrumentModel.instrument_type.in_(["FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK"]),
            )
            if active_only:
                stmt = stmt.filter(
                    InstrumentModel.is_active == True,  # noqa: E712
                    or_(InstrumentModel.expiry.is_(None), InstrumentModel.expiry >= today_str),
                )
            if exchange:
                stmt = stmt.filter(InstrumentModel.exchange == exchange.strip().upper())
            if expiry:
                stmt = stmt.filter(InstrumentModel.expiry == expiry.strip())
            if instrument_type:
                stmt = stmt.filter(InstrumentModel.instrument_type == instrument_type.strip().upper())
            if option_type:
                stmt = stmt.filter(InstrumentModel.option_type == option_type.strip().upper())
            stmt = stmt.order_by(InstrumentModel.expiry.asc(), InstrumentModel.strike.asc(), InstrumentModel.option_type.asc())
            return [self._row_to_dict(r) for r in stmt.all()]

    def get_option_underlyings(self, limit: Optional[int] = None, offset: int = 0) -> List[str]:
        """Symbols that have unexpired listed option contracts, index options first."""
        with self.SessionLocal() as session:
            stmt = (
                session.query(InstrumentModel.underlying_symbol)
                .filter(
                    InstrumentModel.is_active == True,  # noqa: E712
                    InstrumentModel.is_valid == True,  # noqa: E712
                    InstrumentModel.instrument_type.in_(["OPTIDX", "OPTSTK"]),
                    InstrumentModel.expiry >= _now_ist().strftime("%Y-%m-%d"),
                )
                .group_by(InstrumentModel.underlying_symbol)
                .order_by(
                    func.min(case((InstrumentModel.instrument_type == "OPTIDX", 0), else_=1)),
                    InstrumentModel.underlying_symbol,
                )
            )
            if offset > 0:
                stmt = stmt.offset(offset)
            if limit is not None and limit > 0:
                stmt = stmt.limit(limit)
            return [row[0] for row in stmt.all()]

    def get_expiries(self, underlying: str, exchange: Optional[str] = None) -> List[str]:
        contracts = self.get_fno_contracts(underlying, exchange=exchange)
        return sorted({c["expiry"] for c in contracts if c.get("expiry")})

    def get_strikes(self, underlying: str, expiry: Optional[str] = None, exchange: Optional[str] = None) -> List[float]:
        contracts = self.get_fno_contracts(underlying, exchange=exchange, expiry=expiry)
        return sorted({float(c["strike"]) for c in contracts if c.get("strike") is not None})

    def get_lot_size(self, underlying: str, exchange: Optional[str] = None) -> Optional[int]:
        """Lot size of the nearest contract."""
        with self.SessionLocal() as session:
            stmt = session.query(InstrumentModel.lot_size).filter(
                InstrumentModel.underlying_symbol == underlying.strip().upper(),
                InstrumentModel.is_active == True,  # noqa: E712
                InstrumentModel.is_valid == True,  # noqa: E712
                InstrumentModel.instrument_type.in_(["FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK"]),
                InstrumentModel.expiry >= _now_ist().strftime("%Y-%m-%d"),
            )
            if exchange:
                stmt = stmt.filter(InstrumentModel.exchange == exchange.strip().upper())
            row = stmt.order_by(InstrumentModel.expiry.asc()).first()
            return int(row[0]) if row else None

    def get_stats(self) -> Dict[str, Any]:
        with self.SessionLocal() as session:
            rows = (
                session.query(
                    InstrumentModel.exchange,
                    InstrumentModel.instrument_type,
                    func.count(InstrumentModel.instrument_uid),
                )
                .filter(InstrumentModel.is_active == True)  # noqa: E712
                .group_by(InstrumentModel.exchange, InstrumentModel.instrument_type)
                .all()
            )
            by_exchange_type: Dict[str, Dict[str, int]] = {}
            total_active = 0
            for ex, itype, cnt in rows:
                by_exchange_type.setdefault(ex, {})[itype] = int(cnt)
                total_active += int(cnt)

            delisted_count = (
                session.query(func.count(InstrumentModel.instrument_uid))
                .filter(InstrumentModel.is_active == False)  # noqa: E712
                .scalar()
                or 0
            )
            newly_listed_count = (
                session.query(func.count(InstrumentModel.instrument_uid))
                .filter(InstrumentModel.is_active == True, InstrumentModel.is_newly_listed == True)  # noqa: E712
                .scalar()
                or 0
            )
            fno_enabled_underlyings = (
                session.query(func.count(InstrumentModel.instrument_uid))
                .filter(
                    InstrumentModel.is_active == True,  # noqa: E712
                    InstrumentModel.instrument_type.in_(["EQUITY", "INDEX"]),
                    InstrumentModel.has_fno == True,  # noqa: E712
                )
                .scalar()
                or 0
            )
            last_sync = (
                session.query(InstrumentSyncLogModel)
                .order_by(InstrumentSyncLogModel.id.desc())
                .first()
            )
            return {
                "total_active": total_active,
                "delisted_inactive": int(delisted_count),
                "newly_listed": int(newly_listed_count),
                "fno_enabled_underlyings": int(fno_enabled_underlyings),
                "by_exchange_type": by_exchange_type,
                "last_sync": {
                    "provider": last_sync.provider,
                    "exchange_segment": last_sync.exchange_segment,
                    "status": last_sync.status,
                    "synced_at": last_sync.synced_at,
                }
                if last_sync
                else None,
            }
