"""Live NSE Corporate Announcements & Market News Service for StockYari V5.

Polls NSE corporate announcements asynchronously/synchronously, classifies
earnings, board meetings, order wins, dividends, block deals, and regulatory
actions, deduplicates by announcement_id, persists to `market_news`, and
feeds high-impact catalysts into MarketIntelligenceEngine.
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import httpx

IST = ZoneInfo("Asia/Kolkata")
log = logging.getLogger("stockyari.intelligence.news")

NSE_HOME_URL = "https://www.nseindia.com"
NSE_ANNOUNCEMENTS_URL = "https://www.nseindia.com/api/corporate-announcements?index=equities"

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-announcements",
}


def classify_announcement(subject: str, details: str = "") -> tuple[str, str]:
    text = f"{subject} {details}".lower()
    if any(k in text for k in ("financial result", "quarterly result", "earnings", "q1", "q2", "q3", "q4", "audited")):
        return "EARNINGS", "HIGH"
    if any(k in text for k in ("order", "contract", "award", "loa", "letter of award")):
        return "ORDER_WIN", "HIGH"
    if any(k in text for k in ("sebi", "regulatory", "penalty", "show cause", "investigation", "suspension")):
        return "REGULATORY", "HIGH"
    if any(k in text for k in ("block deal", "bulk deal", "acquisition", "merger", "demerger", "buyback")):
        return "BLOCK_DEAL", "HIGH"
    if any(k in text for k in ("dividend", "bonus", "split", "rights issue")):
        return "DIVIDEND", "MEDIUM"
    if any(k in text for k in ("board meeting", "agm", "egm", "investor meet", "analyst meet")):
        return "BOARD_MEETING", "MEDIUM"
    return "CORPORATE_ACTION", "LOW"


def _published_iso(raw: str) -> str:
    """NSE writes 22-Dec-2026 10:12:45, which neither sorts nor compares; store Indian time in ISO form."""
    for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=IST).isoformat()
        except ValueError:
            continue
    return raw


def _make_announcement_id(symbol: str, headline: str, published_at: str, seq_id: Any = None) -> str:
    if seq_id:
        return f"NSE-{symbol}-{seq_id}"
    digest = hashlib.sha256(f"{symbol}|{headline}|{published_at}".encode("utf-8")).hexdigest()[:16]
    return f"NSE-{symbol}-{digest}"


class MarketNewsService:
    """Polls, deduplicates, stores, and routes live NSE corporate announcements."""

    def __init__(self, http_client: Optional[httpx.Client] = None):
        self._http = http_client
        self.last_status: str = "IDLE"
        self.last_error: Optional[str] = None
        self.last_polled_at: Optional[str] = None

    @staticmethod
    def normalize_nse_announcements(
        payload: Any,
        tracked_symbols: Optional[set[str]] = None,
    ) -> List[Dict[str, Any]]:
        if not isinstance(payload, list):
            return []
        now_ts = datetime.now(IST).isoformat()
        items: List[Dict[str, Any]] = []
        seen_ids: set[str] = set()

        for row in payload:
            if not isinstance(row, dict):
                continue
            symbol = str(row.get("symbol") or "").strip().upper()
            if not symbol:
                continue
            if tracked_symbols and symbol not in tracked_symbols:
                continue

            headline = str(row.get("desc") or row.get("sm_desc") or row.get("subject") or "").strip()
            summary = str(row.get("attchmntText") or row.get("details") or headline).strip()
            if not headline:
                continue

            published_at = str(row.get("an_dt") or row.get("exchdisstime") or row.get("sort_date") or now_ts).strip()
            ann_id = _make_announcement_id(symbol, headline, published_at, row.get("seq_id"))
            if ann_id in seen_ids:
                continue
            seen_ids.add(ann_id)

            category, impact_level = classify_announcement(headline, summary)
            url = str(row.get("attchmntFile") or row.get("url") or "").strip()
            items.append({
                "announcement_id": ann_id,
                "symbol": symbol,
                "category": category,
                "headline": headline[:300],
                "summary": summary[:800],
                "impact_level": impact_level,
                "source": "NSE_CORPORATE_ANNOUNCEMENTS",
                "published_at": _published_iso(published_at),
                "fetched_at": now_ts,
                "url": url,
            })
        return items

    def fetch_announcements(self, tracked_symbols: Optional[set[str]] = None) -> Dict[str, Any]:
        owns_client = self._http is None
        client = self._http or httpx.Client(timeout=10.0, follow_redirects=True, headers=DEFAULT_HEADERS)
        try:
            client.get(NSE_HOME_URL, headers=DEFAULT_HEADERS)
            resp = client.get(NSE_ANNOUNCEMENTS_URL, headers=DEFAULT_HEADERS)
            resp.raise_for_status()
            payload = resp.json()
            items = self.normalize_nse_announcements(payload, tracked_symbols=tracked_symbols)
            self.last_status = "LIVE"
            self.last_error = None
            self.last_polled_at = datetime.now(IST).isoformat()
            return {"ok": True, "status": "LIVE", "items": items}
        except Exception as exc:
            self.last_status = "UNAVAILABLE"
            self.last_error = str(exc)
            log.warning("NSE corporate announcement poll failed: %s", exc)
            return {
                "ok": False,
                "status": "UNAVAILABLE",
                "error": str(exc),
                "items": [],
                "polled_at": datetime.now(IST).isoformat(),
            }
        finally:
            if owns_client:
                client.close()

    async def poll_announcements_async(
        self,
        ledger: Any,
        intelligence: Optional[Any] = None,
        tracked_symbols: Optional[set[str]] = None,
    ) -> Dict[str, Any]:
        """Asynchronous market news & corporate announcement poller."""
        if self._http is not None:
            return self.poll_and_store(ledger, intelligence=intelligence, tracked_symbols=tracked_symbols)
        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True, headers=DEFAULT_HEADERS) as client:
                await client.get(NSE_HOME_URL, headers=DEFAULT_HEADERS)
                resp = await client.get(NSE_ANNOUNCEMENTS_URL, headers=DEFAULT_HEADERS)
                resp.raise_for_status()
                payload = resp.json()
            items = self.normalize_nse_announcements(payload, tracked_symbols=tracked_symbols)
            inserted = ledger.upsert_market_news(items)
            self._sync_to_intelligence(items, intelligence)
            self.last_status = "LIVE"
            self.last_error = None
            self.last_polled_at = datetime.now(IST).isoformat()
            return {"ok": True, "status": "LIVE", "fetched": len(items), "inserted": inserted}
        except Exception as exc:
            self.last_status = "UNAVAILABLE"
            self.last_error = str(exc)
            log.warning("Async NSE announcement poll failed: %s", exc)
            return {"ok": False, "status": "UNAVAILABLE", "error": str(exc), "fetched": 0, "inserted": 0}

    def poll_and_store(
        self,
        ledger: Any,
        intelligence: Optional[Any] = None,
        tracked_symbols: Optional[set[str]] = None,
    ) -> Dict[str, Any]:
        res = self.fetch_announcements(tracked_symbols=tracked_symbols)
        if not res.get("ok"):
            return {**res, "fetched": 0, "inserted": 0}
        items = res["items"]
        inserted = ledger.upsert_market_news(items)
        self._sync_to_intelligence(items, intelligence)
        return {"ok": True, "status": "LIVE", "fetched": len(items), "inserted": inserted}

    @staticmethod
    def _sync_to_intelligence(items: List[Dict[str, Any]], intelligence: Optional[Any]) -> None:
        if intelligence is None or not items:
            return
        by_sym: Dict[str, List[Dict[str, Any]]] = {}
        for item in items:
            by_sym.setdefault(item["symbol"], []).append(item)
        for sym, sym_items in by_sym.items():
            intelligence.set_news_catalysts(sym, sym_items)
