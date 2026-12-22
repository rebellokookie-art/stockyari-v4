"""Login, market data and instrument sync through the real vendored SDK over HTTP."""
import time

import pytest

import app.worker as worker
from app.data.failover_manager import MarketDataFailoverManager
from app.data.instrument_master import InstrumentMasterService
from app.data.kotak_neo_provider import KotakNeoMarketDataProvider
from app.data.upstox_provider import UpstoxMarketDataProvider
from app.models.schemas import DataStatus
from app.portfolio.ledger_store import PersistentLedgerStore
from tests.kotak_server import CONSUMER_KEY, CREDENTIALS, TOTP_SECRET, KotakServer
from tests.test_v5_kotak_scrip_master import BSE_CM, NSE_CM, nse_fo

FILES = {
    "cde_fo.csv": "x\n", "nse_fo.csv": nse_fo(), "bse_fo.csv": "pSymbol\n", "nse_com.csv": "x\n",
    "bse_cm-v1.csv": BSE_CM, "nse_cm-v1.csv": NSE_CM,
}


@pytest.fixture
def server(monkeypatch):
    kotak = KotakServer(FILES, prices={("nse_cm", "2885"): 1310.5, ("nse_cm", "11915"): 21.4}).start()
    kotak.point_sdk_here(monkeypatch)
    for name, value in {
        "KOTAK_CONSUMER_KEY": CONSUMER_KEY, "KOTAK_TOTP_SECRET": TOTP_SECRET, "KOTAK_UCC": CREDENTIALS["ucc"],
        "KOTAK_MOBILE_NUMBER": CREDENTIALS["mobileNumber"], "KOTAK_MPIN": CREDENTIALS["mpin"],
    }.items():
        monkeypatch.setenv(name, value)
    yield kotak
    kotak.shutdown()


def stack():
    kotak = KotakNeoMarketDataProvider()
    master = InstrumentMasterService(PersistentLedgerStore(":memory:").SessionLocal, kotak_provider=kotak)
    failover = MarketDataFailoverManager(kotak=kotak, upstox=UpstoxMarketDataProvider(access_token=""), instrument_master=master)
    return kotak, master, failover


def test_worker_login_generates_a_totp_and_completes_both_steps(server):
    kotak, _, _ = stack()
    assert worker._login_kotak_from_environment(kotak, force=True) is True
    assert (kotak.session_active, kotak.is_ws_ready(), kotak.last_error) == (True, True, None)
    assert server.requests[:2] == ["/login/1.0/tradeApiLogin", "/login/1.0/tradeApiValidate"]


@pytest.mark.parametrize("name,value", [("KOTAK_TOTP_SECRET", "KRSXG5CTMVRXEZLU"), ("KOTAK_MPIN", "000000")])
def test_rejected_login_leaves_no_session_but_market_data_keeps_working(server, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    kotak, _, failover = stack()
    assert worker._login_kotak_from_environment(kotak, force=True) is False
    assert (kotak.session_active, kotak.is_ws_ready()) == (False, False)
    assert value not in (kotak.last_error or "")
    assert failover.get_quote("NIFTY").status == DataStatus.LIVE  # quotes need only the consumer key


def test_failed_refresh_ends_the_session_without_stopping_quotes(server, monkeypatch):
    kotak, _, failover = stack()
    worker._login_kotak_from_environment(kotak, force=True)
    monkeypatch.setenv("KOTAK_MPIN", "000000")
    worker._login_kotak_from_environment(kotak, force=True)
    assert kotak.session_active is False
    assert failover.get_quote("NIFTY").ltp == 24600.0


def test_wrong_consumer_key_is_reported_and_yields_no_prices(server, monkeypatch):
    monkeypatch.setenv("KOTAK_CONSUMER_KEY", "wrong")
    kotak, _, failover = stack()
    quote = failover.get_quote("NIFTY")
    assert (quote.status, quote.ltp) == (DataStatus.UNAVAILABLE, 0.0)
    assert "Invalid consumer key" in kotak.last_error


def test_instrument_sync_downloads_the_files_and_makes_stocks_quotable(server):
    kotak, master, failover = stack()
    result = master.sync_all(segments=["nse_cm", "bse_cm", "nse_fo"])
    assert [(s["exchange_segment"], s["status"], s["provider"]) for s in result["segments"]] == [
        (seg, "SUCCESS", "KOTAK_NEO_API") for seg in ("nse_cm", "nse_fo", "bse_cm")]
    quotes = failover.get_quotes_batch(["RELIANCE", "YESBANK", "NIFTY", "INDIAVIX", "BAJAJ-AUTO"])
    assert {s: q.ltp for s, q in quotes.items()} == {
        "RELIANCE": 1310.5, "YESBANK": 21.4, "NIFTY": 24600.0, "INDIAVIX": 14.0, "BAJAJ-AUTO": 0.0}
    assert quotes["RELIANCE"].status == DataStatus.LIVE
    assert failover.get_active_universe(limit=2) == ["RELIANCE", "BAJAJ-AUTO"]


def test_history_is_paced_retried_after_throttling_and_accepts_rows_without_open_interest(server):
    kotak, master, failover = stack()
    master.sync_all(segments=["nse_cm"])
    server.last_history = time.monotonic()  # someone else on the same key has just used the slot
    started = time.monotonic()
    candles = [failover.get_historical_candles(sym, "15m", 10) for sym in ("RELIANCE", "YESBANK")]
    assert [(c["data_status"], len(c["candles"])) for c in candles] == [("LIVE", 60)] * 2
    assert time.monotonic() - started > 1.0
    assert failover.get_historical_candles("BAJAJ-AUTO", "15m", 10)["data_status"] == "UNAVAILABLE"
    assert kotak.is_healthy()


def test_a_whole_session_never_calls_an_order_endpoint(server):
    kotak, master, failover = stack()
    worker._login_kotak_from_environment(kotak, force=True)
    master.sync_all(segments=["nse_cm", "nse_fo"])
    failover.get_quotes_batch(["RELIANCE", "NIFTY"])
    failover.get_option_chain("NIFTY")
    allowed = ("/login/", "/5config/", "/script-details/1.0/", "/files/", "/market-data/1.0/")
    assert server.requests and all(path.startswith(allowed) for path in server.requests)
