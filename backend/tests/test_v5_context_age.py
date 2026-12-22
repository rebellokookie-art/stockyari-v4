"""News and institutional flows lose their meaning; old ones must not keep producing signals."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.autonomy.specialist_agents import AgentInput, InstitutionalIntelligenceAgent, SignalDirection
from app.config import NEWS_MAX_AGE_HOURS
from app.intelligence.news_service import MarketNewsService
from app.portfolio.ledger_store import PersistentLedgerStore

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 22, 10, 30, tzinfo=IST)


def test_nse_dates_are_stored_so_that_they_sort():
    rows = [{"symbol": "ABC", "desc": "Order win", "an_dt": raw, "seq_id": i}
            for i, raw in enumerate(["31-Jan-2026 18:00:00", "22-Dec-2026 10:12:45"])]
    published = [item["published_at"] for item in MarketNewsService.normalize_nse_announcements(rows)]
    assert published == ["2026-01-31T18:00:00+05:30", "2026-12-22T10:12:45+05:30"]
    assert max(published) == published[1]


def test_agents_see_only_recent_announcements_and_the_newest_first():
    ledger, now = PersistentLedgerStore(), datetime.now(IST)

    def item(name, hours, published):
        return {"announcement_id": name, "symbol": "ABC", "headline": name, "published_at": published,
                "fetched_at": (now - timedelta(hours=hours)).isoformat()}

    # The middle one has the text date of an earlier release, which sorts above every ISO date.
    ledger.upsert_market_news([item("old", 24 * 90, "31-Jan-2026 18:00:00"), item("friday", 65, "31-Dec-2025 18:00:00"),
                               item("today", 1, now.isoformat())])
    recent = ledger.get_market_news(symbol="ABC", limit=10, max_age_hours=NEWS_MAX_AGE_HOURS)
    assert [n["headline"] for n in recent] == ["today", "friday"]
    assert len(ledger.get_market_news(symbol="ABC")) == 3  # the app still lists the history


@pytest.mark.parametrize("day,direction", [
    ("2026-12-21", SignalDirection.BULLISH), ("2026-12-17", SignalDirection.BULLISH),
    ("2026-12-01", SignalDirection.UNAVAILABLE), (None, SignalDirection.UNAVAILABLE),
])
def test_old_institutional_flows_give_no_signal(day, direction):
    flows = {"fii_cash_net": 1800.0, "dii_cash_net": 950.0, "date": day}
    assert InstitutionalIntelligenceAgent().analyze(AgentInput(symbol="ABC", fii_dii=flows, now_ist=NOW)).direction == direction
