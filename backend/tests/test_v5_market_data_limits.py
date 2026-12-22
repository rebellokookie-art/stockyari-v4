"""Broker limits measured on the live Kotak API, and what the app does when it meets them."""
from datetime import timedelta

import httpx
import pytest

from app.data.failover_manager import CANDLE_CACHE_SIZE
from app.data.kotak_neo_provider import MAX_QUOTES_PER_CALL, KotakNeoMarketDataProvider
from app.data.upstox_provider import UpstoxMarketDataProvider
from app.models.schemas import DataStatus
from app.portfolio.ledger_store import PersistentLedgerStore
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


def test_two_processes_share_one_history_allowance(tmp_path):
    db = str(tmp_path / "ledger.db")
    web, worker = PersistentLedgerStore(db), PersistentLedgerStore(db)
    waits = [ledger.reserve_slot("h", 1.0, max_wait=5.0) for ledger in (web, worker, web, worker)]
    assert waits == pytest.approx([0, 1, 2, 3], abs=0.3)
    assert web.reserve_slot("h", 1.0, max_wait=2.0) is None  # too long a queue: nothing is reserved
    assert worker.reserve_slot("h", 1.0, max_wait=5.0) == pytest.approx(4, abs=0.4)
    web.save_state("pacing:h", {"next_free": 4e9})  # written by a machine with a wrong clock
    assert web.reserve_slot("h", 1.0, max_wait=1.0) == 0


def test_candles_are_reused_only_within_the_open_bar(market):
    _, failover = build_stack(market)
    first = failover.get_historical_candles("STOCK000", "15m", 10)
    again = failover.get_historical_candles("STOCK000", "15m", 10)
    assert (first["data_status"], again["data_status"]) == ("LIVE", "DELAYED")
    assert again["last_updated_at"] == first["last_updated_at"]
    market.now = SESSION + timedelta(minutes=15, seconds=1)
    assert failover.get_historical_candles("STOCK000", "15m", 10)["data_status"] == "LIVE"
    assert market.history_calls == ["STOCK000", "STOCK000"]


def test_the_open_bar_follows_the_quote_between_candle_requests(market, monkeypatch):
    market.now = SESSION.replace(minute=31)  # one minute into the 10:30 bar
    _, failover = build_stack(market)
    opened = [[SESSION.isoformat(), 200.0, 200.5, 199.8, 200.0, 900, None]]
    earlier = [[(SESSION - timedelta(minutes=15 * i)).isoformat(), 200, 201, 199, 200, 30000, None] for i in range(25, 0, -1)]
    monkeypatch.setattr(market, "historical_data", lambda **kw: {"status": "success", "data": {"candles": earlier + opened}})
    failover.get_quotes_batch(["STOCK000"])  # 900,000 shares traded today so far
    assert failover.get_historical_candles("STOCK000", "15m", 10)["candles"][-1]["volume"] == 900
    real, market.prices["STOCK000"] = market.quotes, 202.0
    monkeypatch.setattr(market, "quotes", lambda *a, **kw: [{**row, "last_volume": "942000"} for row in real(*a, **kw)])
    market.now = SESSION.replace(minute=41)
    failover.get_quotes_batch(["STOCK000"])
    bars = failover.get_historical_candles("STOCK000", "15m", 10)["candles"]
    assert (bars[-1]["close"], bars[-1]["high"], bars[-1]["low"], bars[-1]["volume"]) == (202.0, 202.0, 199.8, 42900)
    assert bars[-2]["volume"] == 30000


@pytest.mark.parametrize("hour,minute,status", [(9, 20, "LIVE"), (10, 30, "CACHED"), (15, 29, "CACHED"), (18, 0, "LIVE")])
def test_yesterdays_bars_are_not_live_during_the_session(market, monkeypatch, hour, minute, status):
    market.now = SESSION.replace(hour=hour, minute=minute)
    _, failover = build_stack(market)
    bars = [[(SESSION - timedelta(days=1, minutes=15 * i)).isoformat(), 200, 201, 199, 200, 30000, None] for i in range(30, 0, -1)]
    monkeypatch.setattr(market, "historical_data", lambda **kw: {"status": "success", "data": {"candles": bars}})
    answers = [failover.get_historical_candles("STOCK000", "15m", 10)["data_status"] for _ in range(2)]
    assert answers == [status, "DELAYED" if status == "LIVE" else status]  # reuse must not make them look better


def test_upstox_candles_include_the_running_session(monkeypatch):
    def answer(request):
        if "/intraday/" in request.url.path:
            rows = [["2026-12-22T10:15:00+05:30", 103, 104, 102, 103.5, 700, 0], ["2026-12-22T10:00:00+05:30", 102, 103, 101, 103, 600, 0]]
        else:
            rows = [["2026-12-21T15:15:00+05:30", 101, 102, 100, 102, 500, 0], ["2026-12-21T15:00:00+05:30", 100, 101, 99, 101, 400, 0]]
        return httpx.Response(200, json={"status": "success", "data": {"candles": rows}}, request=request)

    provider = UpstoxMarketDataProvider("token", http_client=httpx.Client(transport=httpx.MockTransport(answer)))
    bars = provider.get_historical_candles("NIFTY", "15minute", 10)
    assert [bar["ts"][5:16] for bar in bars] == ["12-21T15:00", "12-21T15:15", "12-22T10:00", "12-22T10:15"]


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


def read_quote(provider, lead):
    """The same trade as each broker reports it, `lead` seconds ahead of our clock."""
    traded = SESSION + timedelta(seconds=lead)
    if isinstance(provider, KotakNeoMarketDataProvider):
        return provider._parse_quote_row("ABC", {"ltp": "100", "lstup_time": traded.timestamp()}, SESSION)
    return provider._parse_quote_obj("ABC", {"last_price": 100, "last_trade_time": str(int(traded.timestamp() * 1000)),
                                             "timestamp": SESSION.isoformat()}, SESSION)


@pytest.mark.parametrize("provider", [KotakNeoMarketDataProvider("ck"), UpstoxMarketDataProvider("token")],
                         ids=["kotak", "upstox"])
@pytest.mark.parametrize("lead,usable", [(-14, True), (0, True), (0.4, True), (4.9, True), (30, False), (-16, False)])
def test_a_slightly_fast_broker_clock_does_not_make_prices_unusable(provider, lead, usable):
    quote = read_quote(provider, lead)
    assert quote.executable_at("ABC", SESSION, 15) is usable
    assert quote.exchange_timestamp <= SESSION


def test_upstox_answer_time_does_not_make_an_old_trade_look_live():
    answered = {"last_price": 52.05, "timestamp": SESSION.isoformat()}  # the documented field: time of the answer
    provider = UpstoxMarketDataProvider("token")
    closed = provider._parse_quote_obj("ABC", {**answered, "last_trade_time": str(int((SESSION.timestamp() - 7200) * 1000))}, SESSION)
    never = provider._parse_quote_obj("ABC", answered, SESSION)
    index = provider._parse_quote_obj("NIFTY", {**answered, "last_price": 24600}, SESSION)
    assert (closed.status, closed.executable_at("ABC", SESSION, 15)) == (DataStatus.DELAYED, False)
    assert never.executable_at("ABC", SESSION, 15) is False
    assert (index.status, index.executable_at("NIFTY", SESSION, 15)) == (DataStatus.LIVE, True)
