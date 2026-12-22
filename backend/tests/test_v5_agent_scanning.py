"""The ten agents scan the live instrument master, on fresh quotes, as the production worker runs them."""
import pytest

from app.autonomy.independent_agents import SCAN_PAGE_SIZE, IndependentAgentManager
from app.data.failover_manager import CORE_BENCHMARK_SYMBOLS
from app.portfolio.demo_account import TEN_AGENT_IDS
from app.worker import run_single_worker_tick
from tests.market_sim import SESSION, SimulatedMarket, build_stack, listing

SYMBOLS = [f"STOCK{i:03d}" for i in range(90)]


@pytest.fixture
def market(monkeypatch):
    sim = SimulatedMarket(SYMBOLS)
    sim.pin_clock(monkeypatch)
    return sim


def runtime(orchestrator, agent_id):
    return orchestrator.ledger.load_state(f"agent_runtime:{agent_id}")


def test_agents_trade_on_quotes_that_arrive_after_the_tick_started(market):
    orchestrator, failover = build_stack(market)
    summary = run_single_worker_tick(orchestrator, failover)  # exactly as the scheduler calls it

    assert summary["cycle"]["status"] == "OK"
    assert market.now > SESSION  # network calls took time during the tick
    actions = {aid: runtime(orchestrator, aid)["decision_logs"][0]["action"] for aid in TEN_AGENT_IDS}
    assert "BLOCKED_STALE_OR_UNCERTAIN" not in actions.values(), actions
    openers = {t["trade_context"].get("agent_id") for t in orchestrator.ledger.get_open_trades()}
    assert openers & set(TEN_AGENT_IDS), actions


def test_first_tick_gives_every_equity_agent_a_different_page_of_listed_symbols(market):
    orchestrator, failover = build_stack(market)
    run_single_worker_tick(orchestrator, failover)
    pages = {aid: runtime(orchestrator, aid)["scan_symbols"] for aid in TEN_AGENT_IDS if aid != "options_intelligence"}
    scanned = [sym for page in pages.values() for sym in page]
    assert all(len(page) == SCAN_PAGE_SIZE for page in pages.values())
    assert len(scanned) == len(set(scanned))
    assert set(scanned) <= set(SYMBOLS)
    shown = {a["agent_id"]: a["watchlist"] for a in orchestrator.build_agents_dashboard()["agents"]}
    assert {aid: shown[aid] for aid in pages} == pages  # the dashboard shows what was really scanned


def test_one_agent_covers_the_whole_universe_and_starts_over(market):
    orchestrator, failover = build_stack(market)
    agents = IndependentAgentManager(orchestrator)
    pages = [agents.run_agent_cycle("technical_analysis", failover)["scan_symbols"] for _ in range(16)]
    assert [sym for page in pages[:15] for sym in page] == SYMBOLS
    assert pages[15] == pages[0]


def test_illiquid_symbols_are_neither_analysed_nor_traded(market):
    market.last_trade_age = {sym: 900 for sym in SYMBOLS}
    orchestrator, failover = build_stack(market)
    result = IndependentAgentManager(orchestrator).run_agent_cycle("technical_analysis", failover)
    assert {s["status"] for s in result["signals"]} == {"BLOCKED_STALE_DATA"}
    assert result["opened_trade"] is None
    assert not set(market.history_calls) & set(SYMBOLS)


def test_a_quote_that_went_stale_during_analysis_cannot_open_a_trade(market, monkeypatch):
    orchestrator, failover = build_stack(market)
    fetch = failover.get_historical_candles

    def slow_history(*args, **kwargs):
        market.last_trade_age = {sym: 60 for sym in SYMBOLS}  # trading stopped while the agent was working
        return fetch(*args, **kwargs)

    monkeypatch.setattr(failover, "get_historical_candles", slow_history)
    result = IndependentAgentManager(orchestrator).run_agent_cycle("technical_analysis", failover)
    assert market.history_calls  # the symbols were live when the scan began
    assert result["opened_trade"] is None
    assert orchestrator.ledger.get_open_trades() == []


def test_options_agent_rotates_through_listed_underlyings_only(market):
    orchestrator, failover = build_stack(market)
    expiry = "2026-12-29"
    names = ["NIFTY", *SYMBOLS[:7]]
    failover.instrument_master.ingest_segment_records(
        [listing(f"{sym}26DEC100CE", str(90000 + i), "nse_fo", "OPTIDX" if sym == "NIFTY" else "OPTSTK",
                 underlying_symbol=sym, expiry=expiry, strike=100, option_type="CE") for i, sym in enumerate(names)],
        "nse_fo", "KOTAK_NEO_API",
    )
    agents = IndependentAgentManager(orchestrator)
    first = agents.run_agent_cycle("options_intelligence", failover)["scan_symbols"]
    second = agents.run_agent_cycle("options_intelligence", failover)["scan_symbols"]
    assert first + second == names
    assert [underlying for _, underlying in market.chain_calls] == names


def test_without_an_instrument_master_nothing_is_scanned(market):
    market.tokens = {}
    orchestrator, failover = build_stack(market)
    agents = IndependentAgentManager(orchestrator)
    for agent_id in TEN_AGENT_IDS:
        result = agents.run_agent_cycle(agent_id, failover)
        assert (result["scan_symbols"], result["opened_trade"]) == ([], None)
        assert runtime(orchestrator, agent_id)["decision_logs"][0]["action"] == "NO_INSTRUMENT_UNIVERSE"


def test_agents_open_nothing_outside_the_regular_session(market):
    market.now = SESSION.replace(hour=9, minute=5)  # pre-open: quotes move but the market is closed
    orchestrator, failover = build_stack(market)
    result = IndependentAgentManager(orchestrator).run_agent_cycle("technical_analysis", failover)
    assert result["opened_trade"] is None
    assert "Outside NSE regular session" in result["reason"]


def test_macro_agent_gets_market_breadth_from_the_scan_page(market):
    market.change.update({sym: -1.0 if i % 3 else 1.0 for i, sym in enumerate(SYMBOLS)})
    orchestrator, failover = build_stack(market)
    run_single_worker_tick(orchestrator, failover)
    assert orchestrator.advance_decline_ratio == pytest.approx(0.5, abs=0.06)
    evidence = [e for s in runtime(orchestrator, "macro_intelligence")["signals"] for e in s["evidence"]]
    assert any("Broad market weakness" in e for e in evidence), evidence


def test_one_unusable_stock_quote_does_not_block_the_whole_cycle(market):
    orchestrator, failover = build_stack(market)
    quotes = failover.get_quotes_batch([*CORE_BENCHMARK_SYMBOLS, *SYMBOLS[:3], "NOTLISTED"])
    assert quotes["NOTLISTED"].status.value == "INVALID"
    assert orchestrator.run_cycle(market.now, quotes, [], nifty_change_pct=1.1, vix=14.0)["status"] == "OK"
    quotes["NIFTY"].exchange_timestamp = SESSION.replace(hour=10, minute=0)
    assert orchestrator.run_cycle(market.now, quotes, [], nifty_change_pct=1.1, vix=14.0)["status"] == "BLOCKED"
