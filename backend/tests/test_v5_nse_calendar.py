"""The holiday calendar against NSE's circulars, and the yearly switch to a new list."""
import json
from datetime import datetime

import pytest

from app.data.nse_calendar import NSE_HOLIDAYS, is_nse_trading_day

# Circular NSE/CMTR/71775 plus the election holiday added by NSE/CMTR/72260.
OFFICIAL_2026 = """2026-01-15 2026-01-26 2026-03-03 2026-03-26 2026-03-31 2026-04-03 2026-04-14 2026-05-01 2026-05-28
2026-06-26 2026-09-14 2026-10-02 2026-10-20 2026-11-10 2026-11-24 2026-12-25""".split()


def open_on(day):
    return is_nse_trading_day(datetime.fromisoformat(f"{day}T10:30:00+05:30"))


def test_2026_matches_the_official_circulars():
    assert sorted(day for day in NSE_HOLIDAYS if day.startswith("2026")) == OFFICIAL_2026
    assert all(datetime.fromisoformat(day).weekday() < 5 for day in NSE_HOLIDAYS)


def test_new_year_stays_blocked_until_its_own_holidays_are_known(monkeypatch):
    monkeypatch.delenv("NSE_HOLIDAYS_JSON", raising=False)
    assert open_on("2026-12-31") == (True, "TRADING_DAY")
    assert "Unverified NSE holiday calendar for year 2027" in open_on("2027-01-01")[1]
    # A correction to an old year says nothing about the new one.
    monkeypatch.setenv("NSE_HOLIDAYS_JSON", json.dumps({"2026-12-30": "Special closure"}))
    assert open_on("2026-12-30")[0] is False
    assert open_on("2027-01-01")[0] is False

    monkeypatch.setenv("NSE_HOLIDAYS_JSON", json.dumps({"2027-01-26": "Republic Day"}))
    assert open_on("2027-01-01") == (True, "TRADING_DAY")
    assert "Republic Day" in open_on("2027-01-26")[1]
    assert open_on("2028-01-03")[0] is False


@pytest.mark.parametrize("value", ["not json", "[]", '{"26-01-2027": "Republic Day"}', "{}{}"])
def test_malformed_override_blocks_trading_instead_of_being_ignored(monkeypatch, value):
    monkeypatch.setenv("NSE_HOLIDAYS_JSON", value)
    assert "failed verification" in open_on("2026-12-22")[1]
