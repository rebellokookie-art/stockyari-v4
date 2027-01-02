"""Fetch real historical NSE OHLCV candles for StockYari V5.2 Market Replay.

Downloads genuine historical NSE market bars from Yahoo Finance chart API
(unauthenticated public endpoint) with conservative rate pacing and saves
them under backend/data/replay/nse_replay_bundle.json with full provenance.

STRICT PAPER_ONLY: read-only market history download; never places orders.
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

import httpx

IST = ZoneInfo("Asia/Kolkata")

YAHOO_SYMBOLS: Dict[str, str] = {
    "NIFTY": "^NSEI",
    "BANKNIFTY": "^NSEBANK",
    "INDIAVIX": "^INDIAVIX",
    "RELIANCE": "RELIANCE.NS",
    "TCS": "TCS.NS",
    "HDFCBANK": "HDFCBANK.NS",
    "SBIN": "SBIN.NS",
    "INFY": "INFY.NS",
}


def fetch_symbol_candles(
    client: httpx.Client,
    stockyari_sym: str,
    yahoo_sym: str,
    interval: str = "15m",
    range_str: str = "5d",
) -> List[Dict[str, Any]]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_sym}"
    resp = client.get(url, params={"interval": interval, "range": range_str})
    resp.raise_for_status()
    payload = resp.json()
    results = (payload.get("chart") or {}).get("result") or []
    if not results:
        return []
    res = results[0]
    timestamps = res.get("timestamp") or []
    quote = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    volumes = quote.get("volume") or []

    candles: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for idx, ts in enumerate(timestamps):
        try:
            o = opens[idx]
            h = highs[idx]
            low_px = lows[idx]
            c = closes[idx]
            v = volumes[idx] if idx < len(volumes) else 0
            if None in (o, h, low_px, c):
                continue
            o_f, h_f, l_f, c_f = float(o), float(h), float(low_px), float(c)
            if min(o_f, h_f, l_f, c_f) <= 0:
                continue
            h_f = max(h_f, o_f, c_f)
            l_f = min(l_f, o_f, c_f)
            ts_iso = datetime.fromtimestamp(int(ts), tz=IST).isoformat()
            if ts_iso in seen:
                continue
            seen.add(ts_iso)
            candles.append({
                "ts": ts_iso,
                "open": round(o_f, 2),
                "high": round(h_f, 2),
                "low": round(l_f, 2),
                "close": round(c_f, 2),
                "volume": int(v or 0),
                "interval": interval,
            })
        except (IndexError, TypeError, ValueError):
            continue
    candles.sort(key=lambda bar: bar["ts"])
    return candles


def fetch_bundle(out_path: Path, interval: str = "15m", range_str: str = "5d") -> Dict[str, Any]:
    headers = {"User-Agent": "Mozilla/5.0 (compatible; StockYariReplay/5.2)"}
    symbols_data: Dict[str, List[Dict[str, Any]]] = {}
    errors: Dict[str, str] = {}
    with httpx.Client(headers=headers, timeout=15.0) as client:
        for sym, y_sym in YAHOO_SYMBOLS.items():
            try:
                bars = fetch_symbol_candles(client, sym, y_sym, interval=interval, range_str=range_str)
                symbols_data[sym] = bars
                print(f"Fetched {sym} ({y_sym}): {len(bars)} bars")
            except Exception as exc:
                errors[sym] = str(exc)
                print(f"FAILED {sym} ({y_sym}): {exc}", file=sys.stderr)
            time.sleep(0.4)

    bundle = {
        "source": "YAHOO_FINANCE_NSE_HISTORICAL",
        "exchange": "NSE",
        "interval": interval,
        "range": range_str,
        "fetched_at": datetime.now(IST).isoformat(),
        "is_live": False,
        "data_label": "HISTORICAL_REPLAY",
        "symbols": symbols_data,
        "errors": errors,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
    print(f"Saved replay bundle -> {out_path}")
    return bundle


if __name__ == "__main__":
    target = Path(__file__).resolve().parent.parent / "data" / "replay" / "nse_replay_bundle.json"
    fetch_bundle(target)
