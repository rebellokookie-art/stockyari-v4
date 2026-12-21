"""Broker limits measured on the live Kotak API, and what the app does when it meets them."""
from datetime import timedelta

import pytest

from app.data.failover_manager import CANDLE_CACHE_SIZE
from app.data.kotak_neo_provider import MAX_QUOTES_PER_CALL, KotakNeoMarketDataProvider
from app.models.schemas import DataStatus
from tests.market_sim import SESSION, SimulatedMarket, build_stack, listing

SYMBOLS = [f"STOCK{i:03d}" for i in range(90)]


@pytest.fixture
def market(monkeypatch):
    sim = SimulatedMarket(SYMBOLS)
    sim.pin_clock(monkeypatch)
    return sim


def test_quote_batches_stay_below_the_size_the_live_api_rejects(market, monkeypatch):
    sizes, real = [], market.quotes

    def capped(instrument_tokens, quote_type="all"):
        sizes.append(len(instrument_tokens))
        if len(instrument_tokens) >= 50:
            return {"fault": {"code": "400", "message": "Please set the Neo symbol max value to 50."}}
        return real(instrument_tokens, quote_type)

    monkeypatch.setattr(market, "quotes", capped)
    _, failover = build_stack(market)
    quotes = failover.get_quotes_batch(SYMBOLS, batch_size=50)
    assert {q.status for q in quotes.values()} == {DataStatus.LIVE}
    assert sizes == [MAX_QUOTES_PER_CALL, MAX_QUOTES_PER_CALL, 10]


def test_illiquid_symbols_cost_one_batch_call_and_never_trip_the_circuit_breaker(market):
    market.last_trade_age = {sym: 900 for sym in SYMBOLS[:30]}
    market.prices.update({sym: 0.0 for sym in SYMBOLS[30:35]})  # suspended: no price at all
    _, failover = build_stack(market)
    quotes = failover.get_quotes_batch(SYMBOLS[:35])
    assert {q.status for q in quotes.values()} == {DataStatus.UNAVAILABLE}
    assert market.quote_calls <= 1 + 5  # one batch, plus one retry for each symbol without any answer
    for sym in SYMBOLS[30:35]:
        failover.kotak.get_quote(sym)
    assert failover.kotak.is_healthy()


def test_indices_are_quoted_by_name_even_when_the_instrument_file_has_a_numeric_token(market):
    _, failover = build_stack(market)
    failover.instrument_master.ingest_segment_records(
        [listing("NIFTY", "26000", kind="INDEX"), listing("INDIAVIX", "26017", kind="INDEX")], "nse_cm", "KOTAK_NEO_API"
    )
    quotes = failover.get_quotes_batch(["NIFTY", "INDIAVIX"])
    assert [quotes[s].ltp for s in ("NIFTY", "INDIAVIX")] == [24600.0, 14.0]


def test_index_history_tries_the_file_token_then_both_spellings(market, monkeypatch):
    asked = []

    def history(neosymbol, **kwargs):
        asked.append(neosymbol)
        return {"fault": {"message": "Invalid neosymbol"}}

    monkeypatch.setattr(market, "historical_data", history)
    _, failover = build_stack(market)
    failover.instrument_master.ingest_segment_records([listing("INDIAVIX", "26017", kind="INDEX")], "nse_cm", "KOTAK_NEO_API")
    assert failover.kotak.get_historical_candles("INDIAVIX", "15m", 10) is None
    assert asked == ["nse_cm|26017", "nse_cm|India VIX", "nse_cm|INDIA VIX"]
    assert failover.kotak.is_healthy()  # a history problem must not stop quotes


def test_history_requests_are_paced_to_one_per_second():
    provider = KotakNeoMarketDataProvider(consumer_key="ck", client_factory=lambda **kw: object())
    assert provider.history_limiter.try_acquire()
    assert not provider.history_limiter.try_acquire()
    assert provider.history_limiter.rate_per_sec == 1.0
    assert provider.rate_limiter.try_acquire()  # quotes have their own, larger allowance


def test_candles_are_reused_only_within_the_open_bar(market):
    _, failover = build_stack(market)
    first = failover.get_historical_candles("STOCK000", "15m", 10)
    again = failover.get_historical_candles("STOCK000", "15m", 10)
    assert (first["data_status"], again["data_status"]) == ("LIVE", "DELAYED")
    assert again["last_updated_at"] == first["last_updated_at"]
    market.now = SESSION + timedelta(minutes=15, seconds=1)
    assert failover.get_historical_candles("STOCK000", "15m", 10)["data_status"] == "LIVE"
    assert market.history_calls == ["STOCK000", "STOCK000"]


def test_candle_cache_cannot_grow_with_the_universe(market):
    _, failover = build_stack(market)
    for i in range(CANDLE_CACHE_SIZE + 40):
        failover._remember_candles(f"S{i}:15m:10", {"last_updated_at": market.now.isoformat()})
    assert len(failover._hist_cache) == CANDLE_CACHE_SIZE
    assert "S0:15m:10" not in failover._hist_cache


def test_opening_bar_is_widened_to_its_auction_open_and_negative_volume_is_dropped():
    rows = [["2026-09-04T09:15:00+05:30", 1304.1, 1312.0, 1306.3, 1310.0, -2800171, None]]
    bar = KotakNeoMarketDataProvider._normalize_candles(rows)[0]
    assert (bar["low"], bar["high"], bar["volume"]) == (1304.1, 1312.0, 0)


def test_bse_index_options_use_the_bse_segment(market):
    _, failover = build_stack(market)
    for name in ("SENSEX", "NIFTY", "STOCK001"):
        failover.get_option_chain(name)
    assert market.chain_calls == [("bse_fo", "SENSEX"), ("nse_fo", "NIFTY"), ("nse_fo", "STOCK001")]
