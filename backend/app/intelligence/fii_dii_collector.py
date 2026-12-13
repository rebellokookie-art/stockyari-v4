"""Automated NSE FII/DII Institutional Flow Collector for StockYari V4.3.

Fetches daily NSE FII/DII cash & F&O activity with proper NSE session cookies,
retry logic, and graceful fallback handling. Never fabricates data on failure.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

import httpx

IST = ZoneInfo("Asia/Kolkata")
log = logging.getLogger("stockyari.intelligence.fii_dii")

NSE_HOME_URL = "https://www.nseindia.com"
NSE_FII_DII_CASH_URL = "https://www.nseindia.com/api/fiidiiTradeReact"

DEFAULT_NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/reports/fii-dii",
}


def normalize_nse_date(raw_date: str) -> str:
    s = (raw_date or "").strip()
    if not s:
        return datetime.now(IST).strftime("%Y-%m-%d")
    for fmt in ("%d-%b-%Y", "%d-%B-%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return s


def _to_float(val: Any) -> float:
    if val is None or val == "":
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    return float(str(val).replace(",", "").strip())


class FiiDiiCollector:
    """Collects daily NSE FII/DII cash & F&O institutional flows and persists to DB."""

    def __init__(self, http_client: Optional[httpx.Client] = None, max_retries: int = 3):
        self._http = http_client
        self.max_retries = max(1, int(max_retries))
        self.last_status: str = "IDLE"
        self.last_error: Optional[str] = None
        self.last_fetched_at: Optional[str] = None

    def _create_client(self) -> httpx.Client:
        return httpx.Client(timeout=10.0, follow_redirects=True, headers=DEFAULT_NSE_HEADERS)

    def fetch_from_nse(self) -> Dict[str, Any]:
        """Fetch latest FII/DII cash & F&O activity from NSE with session warm-up and retries."""
        owns_client = self._http is None
        client = self._http or self._create_client()
        last_exc: Optional[Exception] = None

        try:
            for attempt in range(1, self.max_retries + 1):
                try:
                    # Warm up NSE cookies
                    client.get(NSE_HOME_URL, headers=DEFAULT_NSE_HEADERS)
                    resp = client.get(NSE_FII_DII_CASH_URL, headers=DEFAULT_NSE_HEADERS)
                    resp.raise_for_status()
                    payload = resp.json()
                    parsed = self.parse_nse_payload(payload)
                    if parsed:
                        self.last_status = "LIVE"
                        self.last_error = None
                        self.last_fetched_at = datetime.now(IST).isoformat()
                        return {"ok": True, "status": "LIVE", **parsed}
                    raise ValueError("NSE FII/DII response did not contain FII/DII rows")
                except Exception as exc:
                    last_exc = exc
                    log.warning("NSE FII/DII fetch attempt %d/%d failed: %s", attempt, self.max_retries, exc)
                    if attempt < self.max_retries:
                        time.sleep(0.5 * attempt)

            self.last_status = "UNAVAILABLE"
            self.last_error = str(last_exc) if last_exc else "Unknown NSE FII/DII error"
            return {
                "ok": False,
                "status": "UNAVAILABLE",
                "error": self.last_error,
                "fetched_at": datetime.now(IST).isoformat(),
            }
        finally:
            if owns_client:
                client.close()

    @staticmethod
    def parse_nse_payload(payload: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(payload, list) or not payload:
            return None

        fii_cash: Optional[float] = None
        dii_cash: Optional[float] = None
        fii_fno: float = 0.0
        trade_date: Optional[str] = None

        for row in payload:
            if not isinstance(row, dict):
                continue
            cat = str(row.get("category") or "").upper()
            raw_dt = str(row.get("date") or "")
            if raw_dt and not trade_date:
                trade_date = normalize_nse_date(raw_dt)
            net_val = _to_float(row.get("netValue"))
            if "FII" in cat or "FPI" in cat:
                if "F&O" in cat or "DERIV" in cat:
                    fii_fno = round(net_val, 2)
                else:
                    fii_cash = round(net_val, 2)
            elif "DII" in cat:
                dii_cash = round(net_val, 2)

        if fii_cash is None and dii_cash is None:
            return None

        fii_val = fii_cash or 0.0
        dii_val = dii_cash or 0.0
        total_net = round(fii_val + dii_val + fii_fno, 2)
        return {
            "date": trade_date or datetime.now(IST).strftime("%Y-%m-%d"),
            "fii_cash_net": fii_val,
            "fii_fno_net": fii_fno,
            "dii_cash_net": dii_val,
            "total_net": total_net,
            "raw_source": "NSE_FIIDII_TRADE_REACT",
            "fetched_at": datetime.now(IST).isoformat(),
        }

    def collect_and_store(self, ledger: Any, intelligence: Optional[Any] = None) -> Dict[str, Any]:
        """Fetch from NSE, persist deduplicated row in fii_dii_history, and update intelligence."""
        res = self.fetch_from_nse()
        if not res.get("ok"):
            return res

        saved = ledger.upsert_fii_dii_history(
            trade_date=res["date"],
            fii_cash_net=res["fii_cash_net"],
            dii_cash_net=res["dii_cash_net"],
            fii_fno_net=res.get("fii_fno_net", 0.0),
            total_net=res.get("total_net"),
            raw_source=res.get("raw_source", "NSE_FIIDII_TRADE_REACT"),
            fetched_at=res.get("fetched_at"),
        )
        if intelligence is not None:
            intelligence.set_fii_dii_snapshot(
                fii_net_cr=saved["fii_cash_net"],
                dii_net_cr=saved["dii_cash_net"],
                trade_date=saved["date"],
                source=saved["raw_source"],
                timestamp=saved["fetched_at"],
            )
        return {"ok": True, "status": "LIVE", "record": saved}
