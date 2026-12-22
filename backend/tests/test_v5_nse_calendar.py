"""The holiday calendar against NSE/BSE circulars, special sessions, and the yearly switch."""
import json
from datetime import datetime

import pytest

from app.data.nse_calendar import NSE_HOLIDAYS, get_market_session_status, is_nse_session_open, is_nse_trading_day

# Circular NSE/CMTR/71775 plus the election holiday added by NSE/CMTR/72260.
OFFICIAL_2026 = """2026-01-15 2026-01-26 2026-03-03 2026-03-26 2026-03-31 2026-04-03 2026-04-14 2026-05-01 2026-05-28
2026-06-26 2026-09-14 2026-10-02 2026-10-20 2026-11-10 2026-11-24 2026-12-25""".split()

# Circular NSE/CMTR/78111 & BSE Notice 20261222-8 (22 December 2026).
OFFICIAL_2027 = """2027-01-26 2027-03-10 2027-03-22 2027-03-26 2027-04-14 2027-04-15 2027-04-19 2027-05-17 2027-06-16 2027-10-29""".split()


def open_on(day, hm="10:30"):
    return is_nse_trading_day(datetime.fromisoformat(f"{day}T{hm}:00+05:30"))


def test_2026_and_2027_match_the_official_circulars():
    assert sorted(day for day in NSE_HOLIDAYS if day.startswith("2026")) == OFFICIAL_2026
    assert sorted(day for day in NSE_HOLIDAYS if day.startswith("2027")) == OFFICIAL_2027
    assert all(datetime.fromisoformat(day).weekday() < 5 for day in NSE_HOLIDAYS)


def test_new_year_stays_blocked_until_its_own_holidays_are_known(monkeypatch):
    monkeypatch.delenv("NSE_HOLIDAYS_JSON", raising=False)
    monkeypatch.delenv("NSE_SPECIAL_SESSIONS_JSON", raising=False)
    assert open_on("2026-12-31") == (True, "TRADING_DAY")
    assert open_on("2027-01-01") == (True, "TRADING_DAY")
    assert "Republic Day" in open_on("2027-01-26")[1]
    assert "Diwali Laxmi Pujan" in open_on("2027-10-29")[1]
    assert "Unverified NSE holiday calendar for year 2028" in open_on("2028-01-03")[1]

    # A correction to an old year says nothing about an unverified year.
    monkeypatch.setenv("NSE_HOLIDAYS_JSON", json.dumps({"2027-12-30": "Special closure"}))
    assert open_on("2027-12-30")[0] is False
    assert open_on("2028-01-03")[0] is False

    monkeypatch.setenv("NSE_HOLIDAYS_JSON", json.dumps({"2028-01-26": "Republic Day"}))
    assert open_on("2028-01-03") == (True, "TRADING_DAY")
    assert "Republic Day" in open_on("2028-01-26")[1]
    assert open_on("2029-01-03")[0] is False


def test_special_muhurat_session_opens_only_inside_configured_window(monkeypatch):
    monkeypatch.setenv(
        "NSE_SPECIAL_SESSIONS_JSON",
        json.dumps({"2027-10-29": {"name": "Diwali Muhurat Trading", "start": "18:00", "end": "19:00"}}),
    )
    # Regular morning hours on Diwali remain blocked
    assert open_on("2027-10-29", "10:30")[0] is False
    # Special Muhurat window is open
    ok, reason = open_on("2027-10-29", "18:15")
    assert ok is True and "Diwali Muhurat Trading" in reason
    assert is_nse_session_open(datetime.fromisoformat("2027-10-29T18:15:00+05:30")) == (True, "SPECIAL")
    status = get_market_session_status(datetime.fromisoformat("2027-10-29T18:15:00+05:30"))
    assert status["session_open"] is True and status["session_type"] == "SPECIAL"


@pytest.mark.parametrize("value", ["not json", "[]", '{"26-01-2027": "Republic Day"}', "{}{}"])
def test_malformed_override_blocks_trading_instead_of_being_ignored(monkeypatch, value):
    monkeypatch.setenv("NSE_HOLIDAYS_JSON", value)
    assert "failed verification" in open_on("2026-12-22")[1]


@pytest.mark.parametrize("value", ["not json", "[]", '{"2027-10-29": {"start": "19:00", "end": "18:00"}}'])
def test_malformed_special_session_blocks_trading(monkeypatch, value):
    monkeypatch.setenv("NSE_SPECIAL_SESSIONS_JSON", value)
    assert "failed verification" in open_on("2026-12-22")[1]
