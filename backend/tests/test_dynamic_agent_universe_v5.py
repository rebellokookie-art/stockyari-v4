"""Regression tests for V5 dynamic instrument coverage in independent agents."""

import unittest

from app.autonomy.independent_agents import AGENT_PROFILES, IndependentAgentManager
from app.models.schemas import AssetType


class FakeFailover:
    def __init__(self, pages=None):
        self.pages = pages or {}
        self.calls = []

    def get_active_universe(self, limit=6, offset=0):
        self.calls.append((limit, offset))
        return self.pages.get(offset, [])[:limit]


class DynamicAgentUniverseTests(unittest.TestCase):
    def setUp(self):
        self.manager = object.__new__(IndependentAgentManager)
        self.profile = AGENT_PROFILES["technical_analysis"]

    def test_equity_agent_uses_rotating_dynamic_universe_page(self):
        provider = FakeFailover({
            0: ["NEWCO", "RELIANCE", "TCS", "INFY", "SBIN", "ABC"],
            6: ["NEXTCO", "BSELIST", "ETFONE", "ETFONE", "MIDCAP"],
        })
        runtime = {"universe_offset": 0}

        first = self.manager._symbols_for_cycle(self.profile, provider, runtime)
        second = self.manager._symbols_for_cycle(self.profile, provider, runtime)

        self.assertEqual(first, ["NEWCO", "RELIANCE", "TCS", "INFY", "SBIN", "ABC"])
        self.assertEqual(second, ["NEXTCO", "BSELIST", "ETFONE", "MIDCAP"])
        self.assertEqual(provider.calls, [(6, 0), (6, 6)])
        self.assertEqual(runtime["scan_universe_source"], "DYNAMIC_INSTRUMENT_MASTER")
        self.assertEqual(runtime["universe_offset"], 0)  # short final page wraps

    def test_dynamic_universe_normalizes_and_deduplicates_symbols(self):
        provider = FakeFailover({0: [" newco ", "NEWCO", "abc"]})
        runtime = {"universe_offset": 0}
        result = self.manager._symbols_for_cycle(self.profile, provider, runtime)
        self.assertEqual(result, ["NEWCO", "ABC"])

    def test_options_agent_keeps_supported_index_underlyings(self):
        profile = AGENT_PROFILES["options_intelligence"]
        provider = FakeFailover({0: ["RANDOM_EQUITY"]})
        result = self.manager._symbols_for_cycle(profile, provider, {})
        self.assertEqual(result, profile.watchlist)
        self.assertEqual(provider.calls, [])

    def test_profile_watchlist_is_fallback_when_master_is_unavailable(self):
        provider = FakeFailover()
        runtime = {"universe_offset": 0}
        result = self.manager._symbols_for_cycle(self.profile, provider, runtime)
        self.assertEqual(result, self.profile.watchlist)
        self.assertEqual(runtime["scan_universe_source"], "PROFILE_FALLBACK")


if __name__ == "__main__":
    unittest.main()
