"""The persistent worker: scan cost, position checks between scans, instrument sync retries, order lifecycle."""
from datetime import timedelta

import pytest

from app.models.schemas import AssetType, MarketRegime, Side, TradeProposal
from app.worker import (
    INSTRUMENT_SYNC_TIME, SCAN_CANDLE_LIMIT, build_scanner_candidates, run_eod_squareoff, run_position_monitor,
    run_single_worker_tick, sync_missing_instruments,
)
from tests.market_sim import SESSION, SimulatedMarket, build_stack

SYMBOLS = [f"STOCK{i:03d}" for i in range(90)]


@pytest.fixture
def market(monkeypatch):
    sim = SimulatedMarket(SYMBOLS)
    sim.pin_clock(monkeypatch)
    return sim


def open_trade(orchestrator, failover, symbol="STOCK000", asset_type=AssetType.EQUITY_INTRADAY, stop=0.99, target=1.03):
    quote = failover.get_quote(symbol)
    price = quote.ltp
    result = orchestrator.execute_validated_proposal(
        TradeProposal(f"T-{symbol}", symbol, asset_type, Side.BUY, "TEST", price, round(price * stop, 2),
                      round(price * target, 2), 20.0, MarketRegime.STRONG_BULLISH, "test"),
        quote, quote.received_timestamp,
    )
    assert result["approved"], result["reason"]
    return result["order"]


def test_scan_spends_candle_requests_on_the_biggest_movers(market):
    movers = SYMBOLS[40:40 + SCAN_CANDLE_LIMIT]
    market.change.update({sym: 6.0 for sym in movers})
    _, failover = build_stack(market)
    build_scanner_candidates(failover.get_quotes_batch(SYMBOLS[:70]), failover, regime=MarketRegime.STRONG_BULLISH)
    assert set(market.history_calls) - {"NIFTY"} == set(movers)
    # Kotak candles carry no delivery volume, so one daily request settles it for the whole scan.
    assert len(market.history_calls) == 1 + SCAN_CANDLE_LIMIT + 1


@pytest.mark.parametrize("drift,opens", [(1.0005, True), (1.004, False)])
def test_central_entries_use_the_price_after_the_scan(market, monkeypatch, drift, opens):
    orchestrator, failover = build_stack(market)
    before, real_history = dict(market.prices), market.historical_data

    def moving_market(**kwargs):
        candles = real_history(**kwargs)
        market.prices.update({sym: round(before[sym] * drift, 2) for sym in SYMBOLS})  # while the scan is running
        return candles

    monkeypatch.setattr(market, "historical_data", moving_market)
    orders = run_single_worker_tick(orchestrator, failover)["cycle"]["new_orders"]
    assert bool(orders) is opens  # a setup whose move has already happened is dropped
    for order_id in orders:
        trade = orchestrator.ledger.get_trade(order_id)
        assert trade["entry_price"] == market.prices[trade["symbol"]] != before[trade["symbol"]]


def test_stop_loss_is_hit_between_scans(market):
    orchestrator, failover = build_stack(market)
    order = open_trade(orchestrator, failover)
    assert run_position_monitor(orchestrator, failover) == []
    market.prices["STOCK000"] = 197.5
    assert run_position_monitor(orchestrator, failover) == [f"{order['order_id']}:STOP_LOSS_HIT"]
    assert run_position_monitor(orchestrator, failover) == []  # closed once, by whichever job came first
    closed = orchestrator.ledger.get_trade(order["order_id"])
    assert (closed["exit_price"], closed["net_pnl"] < 0) == (197.5, True)


def test_position_check_ignores_stale_prices_and_closed_markets(market):
    orchestrator, failover = build_stack(market)
    order = open_trade(orchestrator, failover)
    market.prices["STOCK000"] = 150.0
    market.last_trade_age["STOCK000"] = 60
    assert run_position_monitor(orchestrator, failover) == []
    market.last_trade_age.clear()
    market.now = SESSION.replace(hour=16)
    assert run_position_monitor(orchestrator, failover) == []
    assert orchestrator.ledger.get_trade(order["order_id"])["status"] == "OPEN"


def test_intraday_is_squared_off_at_three_and_swing_survives_a_restart(market, tmp_path):
    db = str(tmp_path / "ledger.db")
    orchestrator, failover = build_stack(market, db)
    intraday = open_trade(orchestrator, failover, "STOCK000")
    swing = open_trade(orchestrator, failover, "STOCK001", AssetType.EQUITY_SWING, target=1.04)
    market.now = SESSION.replace(hour=15, minute=0)
    assert run_eod_squareoff(orchestrator, failover) == [intraday["order_id"]]

    restarted, _ = build_stack(market, db)
    assert [t["order_id"] for t in restarted.ledger.get_open_trades()] == [swing["order_id"]]
    assert restarted.risk.open_swing_risk == pytest.approx(swing["allocated_risk"])
    assert list(restarted.risk.open_positions_meta) == ["STOCK001"]
    assert not hasattr(market, "place_order")  # nothing in the cycle asked the broker client for one


def test_empty_instrument_master_blocks_the_central_cycle_and_scans_nothing(market):
    market.tokens = {}
    orchestrator, failover = build_stack(market)
    summary = run_single_worker_tick(orchestrator, failover)
    assert summary["cycle"]["reason"] == "Instrument master invalid."
    assert orchestrator.ledger.get_open_trades() == []
    assert summary["universe_size"] == 3  # benchmarks only


def test_failed_instrument_sync_is_retried_until_every_segment_succeeds(market, monkeypatch):
    _, failover = build_stack(market)
    master = failover.instrument_master
    calls, broken = [], {"nse_fo"}

    def sync_all(segments):
        calls.append(list(segments))
        for segment in set(segments) - broken:
            master.ingest_segment_records(
                [{"exchange": "BSE" if segment.startswith("bse") else "NSE", "exchange_segment": segment,
                  "instrument_type": "EQUITY", "trading_symbol": "ABC"}], segment, "KOTAK_NEO_API")

    monkeypatch.setattr(master, "sync_all", sync_all)
    day = SESSION.date() + timedelta(days=1)
    market.now = SESSION.replace(day=day.day, hour=7)
    assert sync_missing_instruments(master) == []  # yesterday's catalogue is still good before 08:45
    market.now = market.now.replace(hour=INSTRUMENT_SYNC_TIME.hour, minute=INSTRUMENT_SYNC_TIME.minute)
    assert sync_missing_instruments(master) == ["nse_cm", "nse_fo", "bse_cm", "bse_fo"]
    broken.clear()
    assert sync_missing_instruments(master) == ["nse_fo"]
    assert sync_missing_instruments(master) == []
    assert len(calls) == 2
