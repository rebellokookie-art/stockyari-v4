"""NSE India Trading Holiday Calendar with fail-safe year verification.

Prevents autonomous entries on weekends, exchange holidays, and unverified calendar years.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Dict, Set, Tuple
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

VERIFIED_YEARS: Set[int] = {2025, 2026}

# Official NSE Equity / F&O Trading Holidays (YYYY-MM-DD -> Holiday Name)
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
}


def _load_holiday_map() -> Dict[str, str]:
    """Built-in holidays plus those of NSE_HOLIDAYS_JSON, or nothing if that variable is malformed."""
    raw_override = os.getenv("NSE_HOLIDAYS_JSON", "").strip()
    if not raw_override:
        return dict(NSE_HOLIDAYS)
    try:
        extra = {datetime.strptime(day, "%Y-%m-%d").strftime("%Y-%m-%d"): str(name)
                 for day, name in json.loads(raw_override).items()}
    except (ValueError, TypeError, AttributeError):
        return {}
    return {**NSE_HOLIDAYS, **extra}


def is_nse_trading_day(dt_ist: datetime) -> Tuple[bool, str]:
    """Returns (True, 'TRADING_DAY') if dt_ist is a verified NSE trading day, else (False, reason)."""
    dt = dt_ist.astimezone(IST) if dt_ist.tzinfo else dt_ist.replace(tzinfo=IST)

    if dt.weekday() >= 5:
        day_name = "Saturday" if dt.weekday() == 5 else "Sunday"
        return False, f"Weekend ({day_name}): NSE market closed."

    holiday_map = _load_holiday_map()
    if not holiday_map:
        return False, "NSE holiday calendar failed verification (invalid NSE_HOLIDAYS_JSON)."

    # Every year has holidays, so a year without a single one has not been filled in yet.
    if dt.year not in VERIFIED_YEARS and not any(day.startswith(f"{dt.year}-") for day in holiday_map):
        return False, f"Unverified NSE holiday calendar for year {dt.year}; trading blocked safely."

    date_key = dt.strftime("%Y-%m-%d")
    if date_key in holiday_map:
        return False, f"NSE Holiday ({holiday_map[date_key]}): trading blocked."

    return True, "TRADING_DAY"
