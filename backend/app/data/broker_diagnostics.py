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
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

from app.config import RISK_POLICY
from app.data.failover_manager import MarketDataFailoverManager
from app.models.schemas import DataStatus

IST = ZoneInfo("Asia/Kolkata")


def run_broker_diagnostics(failover: MarketDataFailoverManager, attempt_kotak_login: bool = False) -> Dict[str, Any]:
    """Read-only diagnostic check for Kotak Neo and Upstox without placing any orders."""
    now = datetime.now(IST).isoformat()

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
        for sym in ("NIFTY", "RELIANCE"):
            q = kotak.get_quote(sym)
            kotak_quotes[sym] = {
                "ltp": q.ltp,
                "status": q.status.value,
                "delay_seconds": round(q.delay_seconds, 2),
                "source": q.source,
            }
    else:
        for sym in ("NIFTY", "RELIANCE"):
            kotak_quotes[sym] = {
                "ltp": 0.0,
                "status": DataStatus.UNAVAILABLE.value,
                "reason": kotak.last_error or "Kotak Neo session inactive",
            }

    # 2. Upstox Check
    upstox = failover.upstox
    upstox_configured = upstox.is_configured()
    upstox_quotes: Dict[str, Any] = {}
    if upstox.is_healthy():
        for sym in ("NIFTY", "RELIANCE"):
            q = upstox.get_quote(sym)
            upstox_quotes[sym] = {
                "ltp": q.ltp,
                "status": q.status.value,
                "delay_seconds": round(q.delay_seconds, 2),
                "source": q.source,
            }
    else:
        for sym in ("NIFTY", "RELIANCE"):
            upstox_quotes[sym] = {
                "ltp": 0.0,
                "status": DataStatus.UNAVAILABLE.value,
                "reason": upstox.last_error or ("Upstox token not configured" if not upstox_configured else "Upstox circuit open"),
            }

    # 3. Verify PAPER_ONLY & absence of live order-placement endpoints
    live_order_methods_blocked = True
    for forbidden_attr in ("place_order", "modify_order", "cancel_order"):
        if hasattr(kotak, forbidden_attr) or hasattr(upstox, forbidden_attr):
            live_order_methods_blocked = False

    return {
        "timestamp": now,
        "paper_only": RISK_POLICY.EXECUTION_MODE == "PAPER_ONLY",
        "execution_mode": RISK_POLICY.EXECUTION_MODE,
        "live_order_endpoints_blocked": live_order_methods_blocked and RISK_POLICY.EXECUTION_MODE == "PAPER_ONLY",
        "active_provider": failover.active_provider,
        "active_data_status": failover.active_data_status,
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
        "reconciliation_nifty": failover.reconcile_quote("NIFTY") if hasattr(failover, "reconcile_quote") else None,
    }
