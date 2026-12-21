"""Regression tests for V5 dynamic instrument coverage in independent agents."""

import unittest

from app.autonomy.independent_agents import AGENT_PROFILES, IndependentAgentManager
from app.models.schemas import AssetType


class FakeFailover:
    def __init__(self, pages=None, underlyings=()):
        self.pages = pages or {}
        self.underlyings = list(underlyings)
        self.calls = []

    def get_active_universe(self, limit=6, offset=0):
        self.calls.append((limit, offset))
        return self.pages.get(offset, [])[:limit]

    def get_option_underlyings(self, limit=6, offset=0):
        return self.underlyings[offset:offset + limit]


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

    def test_repeated_symbol_on_a_full_page_does_not_restart_the_rotation(self):
        provider = FakeFailover({0: ["A", "A", "B", "C", "D", "E"], 6: ["F"]})
        runtime = {"universe_offset": 0}
        self.manager._symbols_for_cycle(self.profile, provider, runtime)
        self.assertEqual(self.manager._symbols_for_cycle(self.profile, provider, runtime), ["F"])

    def test_options_agent_rotates_through_underlyings_with_listed_options(self):
        profile = AGENT_PROFILES["options_intelligence"]
        names = ["BANKNIFTY", "NIFTY", "AXISBANK", "INFY", "RELIANCE", "SBIN", "TCS"]
        provider = FakeFailover({0: ["CASH_ONLY_STOCK"]}, underlyings=names)
        runtime = {}
        self.assertEqual(self.manager._symbols_for_cycle(profile, provider, runtime), names[:6])
        self.assertEqual(self.manager._symbols_for_cycle(profile, provider, runtime), names[6:])
        self.assertEqual(provider.calls, [])  # never taken from the cash universe

    def test_nothing_is_scanned_when_the_master_is_empty(self):
        for profile in AGENT_PROFILES.values():
            runtime = {}
            self.assertEqual(self.manager._symbols_for_cycle(profile, FakeFailover(), runtime), [])
            self.assertEqual(runtime["scan_universe_source"], "UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
