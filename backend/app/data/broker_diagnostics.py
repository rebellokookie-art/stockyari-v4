"""Read-Only Broker Connection Diagnostics for Kotak Neo & Upstox (StockYari V5).

Tests:
- Kotak Neo auth handshake (using KOTAK_* env vars) & live LTP fetch for NIFTY 50 & RELIANCE
- Upstox token validity (using UPSTOX_* env vars) & fallback quote fetch
- Explicit confirmation that PAPER_ONLY=True and live order endpoints are disabled/blocked.

NEVER logs or exposes API keys, secrets, TOTP seeds, or MPINs.
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Any, Dict
from zoneinfo import ZoneInfo

from app.config import RISK_POLICY
from app.data.failover_manager import MarketDataFailoverManager
from app.models.schemas import DataStatus
from app.security import get_session_secret_status

IST = ZoneInfo("Asia/Kolkata")
DIAGNOSTIC_SYMBOLS = (
    "NIFTY",
    "BANKNIFTY",
    "INDIAVIX",
    "RELIANCE",
    "TCS",
    "HDFCBANK",
    "SBIN",
    "INFY",
)


def _format_diag_quote(q: Any) -> Dict[str, Any]:
    exch_ts = getattr(q, "exchange_timestamp", None)
    recv_ts = getattr(q, "received_timestamp", None)
    return {
        "ltp": q.ltp,
        "status": q.status.value,
        "delay_seconds": round(q.delay_seconds, 2),
        "source": q.source,
        "exchange_timestamp": exch_ts.isoformat() if exch_ts is not None else None,
        "received_timestamp": recv_ts.isoformat() if recv_ts is not None else None,
    }


def run_broker_diagnostics(failover: MarketDataFailoverManager, attempt_kotak_login: bool = False) -> Dict[str, Any]:
    """Read-only diagnostic check for Kotak Neo and Upstox without placing any orders."""
    now = datetime.now(IST).isoformat()
    if hasattr(failover, "sync_shared_sessions"):
        failover.sync_shared_sessions()

    # 1. Kotak Neo Check
    kotak = failover.kotak
    kotak_env_ready = bool(
        (kotak.consumer_key or os.getenv("KOTAK_CONSUMER_KEY", "").strip())
        and os.getenv("KOTAK_MOBILE_NUMBER", "").strip()
        and os.getenv("KOTAK_UCC", "").strip()
        and os.getenv("KOTAK_MPIN", "").strip()
    )
    kotak_consumer_only_ready = bool(kotak.consumer_key or os.getenv("KOTAK_CONSUMER_KEY", "").strip())
    kotak_totp_ready = bool(os.getenv("KOTAK_TOTP_SECRET", "").strip())

    if attempt_kotak_login and not kotak.is_healthy() and kotak_env_ready and kotak_totp_ready:
        from app.worker import _login_kotak_from_environment
        _login_kotak_from_environment(kotak, force=False)

    kotak_quotes: Dict[str, Any] = {}
    if kotak.is_healthy() or (hasattr(kotak, "_ensure_rest_client") and kotak._ensure_rest_client()):
        for sym in DIAGNOSTIC_SYMBOLS:
            kotak_quotes[sym] = _format_diag_quote(kotak.get_quote(sym))
    else:
        for sym in DIAGNOSTIC_SYMBOLS:
            kotak_quotes[sym] = {
                "ltp": 0.0,
                "status": DataStatus.UNAVAILABLE.value,
                "source": "KOTAK_NEO_API",
                "exchange_timestamp": None,
                "received_timestamp": now,
                "reason": kotak.last_error or "Kotak Neo session inactive",
            }

    # 2. Upstox Check
    upstox = failover.upstox
    upstox_configured = upstox.is_configured()
    upstox_quotes: Dict[str, Any] = {}
    if upstox.is_healthy():
        for sym in DIAGNOSTIC_SYMBOLS:
            upstox_quotes[sym] = _format_diag_quote(upstox.get_quote(sym))
    else:
        for sym in DIAGNOSTIC_SYMBOLS:
            upstox_quotes[sym] = {
                "ltp": 0.0,
                "status": DataStatus.UNAVAILABLE.value,
                "source": "UPSTOX_API",
                "exchange_timestamp": None,
                "received_timestamp": now,
                "reason": upstox.last_error or ("Upstox token not configured" if not upstox_configured else "Upstox circuit open"),
            }

    # 3. Verify PAPER_ONLY & absence of live order-placement endpoints
    live_order_methods_blocked = True
    for forbidden_attr in ("place_order", "modify_order", "cancel_order"):
        if hasattr(kotak, forbidden_attr) or hasattr(upstox, forbidden_attr):
            live_order_methods_blocked = False

    session_store = getattr(failover, "_session_store", None)
    session_secret = get_session_secret_status()
    session_sync_status = getattr(failover, "session_sync_status", {})

    return {
        "timestamp": now,
        "paper_only": RISK_POLICY.EXECUTION_MODE == "PAPER_ONLY",
        "execution_mode": RISK_POLICY.EXECUTION_MODE,
        "live_order_endpoints_blocked": live_order_methods_blocked and RISK_POLICY.EXECUTION_MODE == "PAPER_ONLY",
        "active_provider": failover.active_provider,
        "active_data_status": failover.active_data_status,
        "diagnostic_symbols": list(DIAGNOSTIC_SYMBOLS),
        "shared_session_diagnostics": {
            **session_secret,
            "providers": session_sync_status,
            "store_errors": getattr(session_store, "last_session_errors", {}) if session_store is not None else {},
        },
        "kotak_neo": {
            "role": "PRIMARY",
            "configured": kotak_env_ready,
            "consumer_key_configured": kotak_consumer_only_ready,
            "totp_secret_configured": kotak_totp_ready,
            "session_active": kotak.session_active,
            "rest_ready": getattr(kotak, "rest_ready", False),
            "ws_ready": kotak.is_ws_ready() if hasattr(kotak, "is_ws_ready") else kotak.session_active,
            "ws_stream": failover.kotak_ws.status() if hasattr(failover, "kotak_ws") else None,
            "healthy": kotak.is_healthy(),
            "last_login_at": kotak.last_login_at,
            "last_error": kotak.last_error,
            "quotes": kotak_quotes,
        },
        "upstox": {
            "role": "FALLBACK",
            "configured": upstox_configured,
            "ws_stream": failover.upstox_ws.status() if hasattr(failover, "upstox_ws") else None,
            "healthy": upstox.is_healthy(),
            "last_error": upstox.last_error,
            "quotes": upstox_quotes,
        },
        "dhanhq": {
            "role": "OPTIONAL_THIRD_NOT_INTEGRATED",
            "configured": False,
            "status": "NOT_ADDED_PENDING_CREDENTIALS",
            "reason": "DhanHQ Data API v2 requires paid subscription and DHAN_CLIENT_ID/DHAN_ACCESS_TOKEN; not added as dependency without verifiable access.",
        },
        "reconciliation_nifty": failover.reconcile_quote("NIFTY") if hasattr(failover, "reconcile_quote") else None,
    }
