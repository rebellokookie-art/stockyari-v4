"""NSE & BSE India Trading Holiday Calendar with special-session and year-verification safeguards.

Prevents autonomous entries on weekends, exchange holidays, outside market/special sessions,
and unverified calendar years.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, time
from typing import Any, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

VERIFIED_YEARS: Set[int] = {2025, 2026, 2027}

# Official NSE & BSE Equity / F&O Trading Holidays (YYYY-MM-DD -> Holiday Name)
NSE_HOLIDAYS: Dict[str, str] = {
    # 2025
    "2025-02-26": "Mahashivratri",
    "2025-03-14": "Holi",
    "2025-03-31": "Id-Ul-Fitr (Ramadan Eid)",
    "2025-04-10": "Shri Mahavir Jayanti",
    "2025-04-14": "Dr. Baba Saheb Ambedkar Jayanti",
    "2025-04-18": "Good Friday",
    "2025-05-01": "Maharashtra Day",
    "2025-08-15": "Independence Day",
    "2025-08-27": "Ganesh Chaturthi",
    "2025-10-02": "Mahatma Gandhi Jayanti / Dussehra",
    "2025-10-21": "Diwali Laxmi Pujan",
    "2025-10-22": "Diwali Balipratipada",
    "2025-11-05": "Prakash Gurpurb Sri Guru Nanak Dev",
    "2025-12-25": "Christmas",
    # 2026: circulars NSE/CMTR/71775 (12 December 2025) and NSE/CMTR/72260 (12 January 2026)
    "2026-01-15": "Municipal Corporation Election in Maharashtra",
    "2026-01-26": "Republic Day",
    "2026-03-03": "Holi",
    "2026-03-26": "Shri Ram Navami",
    "2026-03-31": "Shri Mahavir Jayanti",
    "2026-04-03": "Good Friday",
    "2026-04-14": "Dr. Baba Saheb Ambedkar Jayanti",
    "2026-05-01": "Maharashtra Day",
    "2026-05-28": "Bakri Id",
    "2026-06-26": "Muharram",
    "2026-09-14": "Ganesh Chaturthi",
    "2026-10-02": "Mahatma Gandhi Jayanti",
    "2026-10-20": "Dussehra",
    "2026-11-10": "Diwali Balipratipada",
    "2026-11-24": "Prakash Gurpurb Sri Guru Nanak Dev",
    "2026-12-25": "Christmas",
    # 2027: NSE circular NSE/CMTR/78111 & BSE Notice 20261222-8 (22 December 2026)
    "2027-01-26": "Republic Day",
    "2027-03-10": "Ramzan Id (Id-Ul-Fitr)",
    "2027-03-22": "Holi",
    "2027-03-26": "Good Friday",
    "2027-04-14": "Dr. Baba Saheb Ambedkar Jayanti",
    "2027-04-15": "Shri Ram Navami",
    "2027-04-19": "Shri Mahavir Jayanti",
    "2027-05-17": "Bakri Id",
    "2027-06-16": "Muharram",
    "2027-10-29": "Diwali Laxmi Pujan",
}

# Built-in special sessions (e.g. Muhurat Trading or special Saturday sessions when timings are officially announced).
# Can be extended via NSE_SPECIAL_SESSIONS_JSON={"YYYY-MM-DD":{"name":"Muhurat Trading","start":"18:00","end":"19:00"}}
SPECIAL_SESSIONS: Dict[str, Dict[str, str]] = {}


def _load_holiday_map() -> Dict[str, str]:
    """Built-in holidays plus those of NSE_HOLIDAYS_JSON, or nothing if that variable is malformed."""
    raw_override = os.getenv("NSE_HOLIDAYS_JSON", "").strip()
    if not raw_override:
        return dict(NSE_HOLIDAYS)
    try:
        parsed = json.loads(raw_override)
        if not isinstance(parsed, dict):
            return {}
        extra = {
            datetime.strptime(day, "%Y-%m-%d").strftime("%Y-%m-%d"): str(name)
            for day, name in parsed.items()
        }
    except (ValueError, TypeError, AttributeError):
        return {}
    return {**NSE_HOLIDAYS, **extra}


def _load_special_sessions() -> Optional[Dict[str, Dict[str, Any]]]:
    """Loads built-in + NSE_SPECIAL_SESSIONS_JSON special trading windows (returns None if malformed)."""
    sessions: Dict[str, Dict[str, Any]] = {}
    for day, spec in SPECIAL_SESSIONS.items():
        sessions[day] = dict(spec)
    raw = os.getenv("NSE_SPECIAL_SESSIONS_JSON", "").strip()
    if not raw:
        return sessions
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            return None
        for day, spec in parsed.items():
            norm_day = datetime.strptime(day, "%Y-%m-%d").strftime("%Y-%m-%d")
            if not isinstance(spec, dict):
                return None
            start_t = datetime.strptime(str(spec["start"]), "%H:%M").time()
            end_t = datetime.strptime(str(spec["end"]), "%H:%M").time()
            if end_t <= start_t:
                return None
            sessions[norm_day] = {
                "name": str(spec.get("name") or "Special Trading Session"),
                "start": start_t.strftime("%H:%M"),
                "end": end_t.strftime("%H:%M"),
            }
    except (ValueError, TypeError, KeyError, AttributeError):
        return None
    return sessions


def get_special_session(dt_ist: datetime) -> Optional[Dict[str, Any]]:
    """Returns special-session metadata if dt_ist falls inside an active special session window."""
    dt = dt_ist.astimezone(IST) if dt_ist.tzinfo else dt_ist.replace(tzinfo=IST)
    sessions = _load_special_sessions()
    if not sessions:
        return None
    date_key = dt.strftime("%Y-%m-%d")
    spec = sessions.get(date_key)
    if not spec:
        return None
    start_t = datetime.strptime(spec["start"], "%H:%M").time()
    end_t = datetime.strptime(spec["end"], "%H:%M").time()
    if start_t <= dt.time() <= end_t:
        return {
            "date": date_key,
            "name": spec["name"],
            "start": spec["start"],
            "end": spec["end"],
        }
    return None


def is_nse_trading_day(dt_ist: datetime) -> Tuple[bool, str]:
    """Returns (True, reason) if dt_ist is a verified NSE/BSE trading day or active special session."""
    dt = dt_ist.astimezone(IST) if dt_ist.tzinfo else dt_ist.replace(tzinfo=IST)

    holiday_map = _load_holiday_map()
    if not holiday_map:
        return False, "NSE holiday calendar failed verification (invalid NSE_HOLIDAYS_JSON)."

    sessions = _load_special_sessions()
    if sessions is None:
        return False, "NSE special session calendar failed verification (invalid NSE_SPECIAL_SESSIONS_JSON)."

    # Every year has holidays, so a year without a single one has not been filled in yet.
    if dt.year not in VERIFIED_YEARS and not any(day.startswith(f"{dt.year}-") for day in holiday_map):
        return False, f"Unverified NSE holiday calendar for year {dt.year}; trading blocked safely."

    date_key = dt.strftime("%Y-%m-%d")
    special = get_special_session(dt)
    if special is not None:
        return True, f"SPECIAL_SESSION ({special['name']}: {special['start']}-{special['end']} IST)"

    if dt.weekday() >= 5:
        day_name = "Saturday" if dt.weekday() == 5 else "Sunday"
        return False, f"Weekend ({day_name}): NSE market closed."

    if date_key in holiday_map:
        return False, f"NSE Holiday ({holiday_map[date_key]}): trading blocked."

    return True, "TRADING_DAY"


def is_nse_session_open(dt_ist: datetime) -> Tuple[bool, str]:
    """Returns (True, session_type) during regular 09:15-15:30 IST or configured special session windows."""
    dt = dt_ist.astimezone(IST) if dt_ist.tzinfo else dt_ist.replace(tzinfo=IST)
    trading_day, reason = is_nse_trading_day(dt)
    if not trading_day:
        return False, reason
    special = get_special_session(dt)
    if special is not None:
        return True, "SPECIAL"
    if time(9, 15) <= dt.time() <= time(15, 30):
        return True, "REGULAR"
    return False, "OUTSIDE_MARKET_HOURS"


def get_market_session_status(dt_ist: Optional[datetime] = None) -> Dict[str, Any]:
    """Comprehensive IST market calendar and session state for API & UI diagnostics."""
    dt = (dt_ist or datetime.now(IST)).astimezone(IST)
    holiday_map = _load_holiday_map()
    trading_day, day_reason = is_nse_trading_day(dt)
    special = get_special_session(dt)
    session_open, session_kind = is_nse_session_open(dt)
    today_key = dt.strftime("%Y-%m-%d")

    upcoming: List[Dict[str, str]] = [
        {"date": d, "name": name}
        for d, name in sorted(holiday_map.items())
        if d >= today_key
    ][:10]

    return {
        "timestamp_ist": dt.isoformat(),
        "date": today_key,
        "trading_day": trading_day,
        "session_open": session_open,
        "session_type": session_kind if session_open else "CLOSED",
        "reason": day_reason if not trading_day else session_kind,
        "special_session": special,
        "verified_years": sorted(VERIFIED_YEARS),
        "upcoming_holidays": upcoming,
    }
