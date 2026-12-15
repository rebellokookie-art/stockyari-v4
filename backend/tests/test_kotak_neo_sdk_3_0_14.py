"""Tests for official Kotak Neo Python SDK (kotakneoapi==3.0.14) integration.

NOTE ON TEST SCOPE:
- All tests in this file run against mocked clients, `httpx.MockTransport`, or mock
  async WebSocket streams because live broker credentials are not present in CI/sandbox.
- Live broker API verification requires real KOTAK_* environment variables.
"""

from __future__ import annotations

import ast
import asyncio
import json
import time
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import httpx
from fastapi.testclient import TestClient

from app.config import RISK_POLICY
from app.data.broker_diagnostics import run_broker_diagnostics
from app.data.failover_manager import MarketDataFailoverManager
from app.data.kotak_neo_provider import KotakNeoMarketDataProvider, KotakSFeedClient
from app.data.providers import MarketDataProvider
from app.data.upstox_provider import UpstoxMarketDataProvider
from app.main import app
from app.models.schemas import DataStatus

IST = ZoneInfo("Asia/Kolkata")


class OfficialSdk3014FakeClient:
    """Mock client matching kotakneoapi 3.0.14 signatures and response shapes."""

    def __init__(self, fail_quotes: bool = False):
        self.fail_quotes = fail_quotes
        self.calls = []
        self.configuration = MagicMock()
        self.configuration.edit_token = "mock-edit-token"
        self.configuration.edit_sid = "mock-edit-sid"

    def totp_login(self, mobile_number: str, ucc: str, totp: str):
        self.calls.append(("totp_login", mobile_number, ucc))
        return {"data": {"token": "view-tok", "sid": "view-sid", "status": "success"}}

    def totp_validate(self, mpin: str):
        self.calls.append(("totp_validate",))
        return {"data": {"token": "edit-tok", "sid": "edit-sid", "status": "success"}}

    def quotes(self, instrument_tokens=None, quote_type="all"):
        self.calls.append(("quotes", instrument_tokens, quote_type))
        if self.fail_quotes:
            raise TimeoutError("Kotak Neo quote timeout")
        now_epoch = str(int(time.time()))
        return [
            {
                "exchange_token": "2885",
                "display_symbol": "RELIANCE-EQ",
                "exchange": "nse_cm",
                "lstup_time": now_epoch,
                "ltp": "1312.5000",
                "last_traded_quantity": "150",
                "total_buy": "45000",
                "total_sell": "52000",
                "last_volume": "1234567",
                "per_change": "1.2500",
                "ohlc": {
                    "open": "1298.00",
                    "high": "1318.00",
                    "low": "1295.50",
                    "close": "1296.30",
                },
                "depth": {
                    "buy": [{"price": "1312.40", "quantity": "200", "orders": "2"}],
                    "sell": [{"price": "1312.60", "quantity": "180", "orders": "3"}],
                },
            }
        ]

    def historical_data(self, neosymbol: str, interval: str, from_date: str, to_date: str):
        self.calls.append(("historical_data", neosymbol, interval, from_date, to_date))
        return {
            "status": "success",
            "interval": interval,
            "data": {
                "candles": [
                    ["2026-12-15T09:15:00+0530", 1300.0, 1310.0, 1298.0, 1308.5, 50000, None],
                    ["2026-12-15T09:30:00+0530", 1308.5, 1315.0, 1305.0, 1312.5, 62000, None],
                ]
            },
        }

    def expiries(self, exchange: str, underlying: str, instrument_type: str | None = None):
        self.calls.append(("expiries", exchange, underlying, instrument_type))
        return {
            "exchange": exchange,
            "underlying": underlying,
            "expiries": ["2026-12-24", "2026-12-31"],
        }

    def option_chain(
        self,
        exchange: str,
        underlying: str,
        expiry: str | None = None,
        instrument_type: str | None = None,
        count: int | None = None,
    ):
        self.calls.append(("option_chain", exchange, underlying, expiry, instrument_type, count))
        return {
            "data": {
                "common_data": {
                    "mktLot": "65",
                    "multiplier": "1",
                    "unlSymbol": underlying,
                    "exSeg": exchange,
                    "expiryDt": expiry or "2026-12-24",
                },
                "call": [
                    {
                        "instrument": {
                            "neoSymbol": "nse_fo|71472",
                            "symbol": "NIFTY26DEC24500CE",
                            "optionType": "CE",
                            "strikePrice": "24500",
                            "moneyness": "ATM",
                        },
                        "quote": {"ltp": "166.75", "volume": 225431},
                        "openInterest": {"current": 1071564, "change": 15000},
                    }
                ],
                "put": [
                    {
                        "instrument": {
                            "neoSymbol": "nse_fo|71473",
                            "symbol": "NIFTY26DEC24500PE",
                            "optionType": "PE",
                            "strikePrice": "24500",
                            "moneyness": "ATM",
                        },
                        "quote": {"ltp": "142.30", "volume": 198200},
                        "openInterest": {"current": 1185000, "change": 22000},
                    }
                ],
            }
        }

    def scrip_master(self, exchange_segment: str | None = None):
        self.calls.append(("scrip_master", exchange_segment))
        return f"https://lapi.kotaksecurities.com/wso2-scripmaster/v1/prod/2026-12-15/transformed-v1/{exchange_segment}-v1.csv"

    def search_scrip(
        self,
        exchange_segment: str = "",
        symbol: str = "",
        expiry: str | None = None,
        option_type: str | None = None,
        strike_price: str | None = None,
        ignore_50multiple: bool = True,
    ):
        self.calls.append(("search_scrip", exchange_segment, symbol))
        return [{"pSymbol": 2885, "pExchSeg": exchange_segment, "pTrdSymbol": f"{symbol.upper()}-EQ"}]

    def create_websocket(self, url: str | None = None, **kwargs):
        self.calls.append(("create_websocket", url))
        return MagicMock()


def test_sdk_3_0_14_import_and_provider_interface():
    import neo_api_client
    from neo_api_client import NeoAPI
    from neo_api_client.websocket.feed import SFeedWebSocket, WsToken

    assert neo_api_client.__version__ == "3.0.14"
    assert NeoAPI is not None
    assert SFeedWebSocket is not None
    assert WsToken("nse_cm", "2885").inputtoken == "nse_cm|2885"

    provider = KotakNeoMarketDataProvider(consumer_key="test-ck")
    assert isinstance(provider, MarketDataProvider)


def test_real_neoapi_sdk_3_0_14_rest_and_websocket_creation_with_mock_transport():
    """Verifies real neo_api_client.NeoAPI (3.0.14) serialization & SFeedWebSocket creation."""
    from neo_api_client import NeoAPI
    from neo_api_client.websocket.feed import SFeedWebSocket

    now_epoch = str(int(time.time()))

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/quotes/" in url:
            return httpx.Response(
                200,
                json=[
                    {
                        "exchange_token": "2885",
                        "exchange": "nse_cm",
                        "lstup_time": now_epoch,
                        "ltp": "1315.00",
                        "last_volume": "50000",
                        "per_change": "0.75",
                    }
                ],
            )
        if "historical" in url:
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "interval": "15min",
                    "data": {"candles": [["2026-12-15T09:15:00+0530", 1300, 1320, 1295, 1315, 10000, None]]},
                },
            )
        if "expiries" in url:
            return httpx.Response(200, json={"exchange": "nse_fo", "underlying": "NIFTY", "expiries": ["2026-12-24"]})
        if "option-chain" in url:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "common_data": {"mktLot": "65", "expiryDt": "2026-12-24"},
                        "call": [{"instrument": {"strikePrice": "24500", "neoSymbol": "nse_fo|1", "symbol": "NIFTY24500CE"}, "quote": {"ltp": "150.0", "volume": 1000}, "openInterest": {"current": 50000}}],
                        "put": [{"instrument": {"strikePrice": "24500", "neoSymbol": "nse_fo|2", "symbol": "NIFTY24500PE"}, "quote": {"ltp": "120.0", "volume": 1200}, "openInterest": {"current": 60000}}],
                    }
                },
            )
        if "tradeApiLogin" in url or "totp/login" in url:
            return httpx.Response(200, json={"data": {"token": "view-tok", "sid": "view-sid", "status": "success"}})
        if "tradeApiValidate" in url or "totp/validate" in url:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "token": "edit-tok",
                        "sid": "edit-sid",
                        "rid": "rid-1",
                        "baseUrl": "https://gw-napi.kotaksecurities.com",
                        "dataCenter": "E41",
                        "status": "success",
                    }
                },
            )
        return httpx.Response(404, json={"error": "not mocked"})

    transport = httpx.MockTransport(handler)
    provider = KotakNeoMarketDataProvider(
        consumer_key="ck-real-sdk",
        client_factory=lambda **kw: NeoAPI(
            consumer_key=kw["consumer_key"],
            environment=kw["environment"],
            transport=transport,
            timeout=10.0,
        ),
    )

    # 1. Consumer-key-only REST access without 2FA
    q = provider.get_quote("RELIANCE")
    assert q.status == DataStatus.LIVE
    assert q.ltp == 1315.0
    assert not provider.is_ws_ready()

    candles = provider.get_historical_candles("RELIANCE", interval="15m", days=5)
    assert candles and candles[0]["close"] == 1315.0

    exps = provider.get_expiries("NIFTY")
    assert exps == ["2026-12-24"]

    oc = provider.get_option_chain("NIFTY")
    assert oc and oc["chain"][0]["ce_ltp"] == 150.0 and oc["chain"][0]["pe_ltp"] == 120.0

    # 2. 2FA unlocks real SFeedWebSocket creation
    login_res = provider.login_totp(totp="123456", mobile_number="+919999999999", ucc="UCC1", mpin="123456")
    assert login_res["ok"] is True
    assert provider.is_ws_ready() is True
    ws = provider.create_websocket_feed()
    assert isinstance(ws, SFeedWebSocket)


def test_missing_or_invalid_timestamps_never_labelled_live():
    """Missing, zero, unparseable, or future timestamps must NEVER be DataStatus.LIVE."""
    provider = KotakNeoMarketDataProvider(
        consumer_key="ck",
        client_factory=lambda **kw: OfficialSdk3014FakeClient(),
    )
    now = datetime.now(IST)

    for bad_ts in (None, "", "0", 0, -1, "invalid-timestamp", (now + timedelta(seconds=60)).isoformat()):
        rec = provider._parse_quote_row(
            "RELIANCE",
            {"ltp": "1312.50", "lstup_time": bad_ts} if bad_ts is not None else {"ltp": "1312.50"},
            now,
        )
        assert rec.status == DataStatus.DELAYED, f"Expected DELAYED for ts={bad_ts!r}, got {rec.status}"
        assert rec.delay_seconds >= 15.0
        assert not rec.executable_at("RELIANCE", now, 15.0)

    # Same rule for WebSocket ticks
    sfeed = KotakSFeedClient(provider)
    sfeed._token_to_symbol = {"nse_cm|2885": "RELIANCE", "2885": "RELIANCE"}
    for bad_ws_ts in (None, 0, "0", "bad-ts", (now + timedelta(seconds=60)).isoformat()):
        ws_rec = sfeed.handle_feed_message({
            "instrument_token": "2885",
            "exchange_segment": "nse_cm",
            "last_traded_price": 1312.5,
            "last_update_time": bad_ws_ts,
        })
        assert ws_rec is not None
        assert ws_rec.status == DataStatus.DELAYED


def test_sfeed_websocket_retry_limit_does_not_reset_and_clean_stop():
    """Verify retry counter is NOT reset after successful connections and stop() exits cleanly."""

    class FakeStream:
        def __init__(self, fail_after_ticks: int = 1):
            self.fail_after_ticks = fail_after_ticks
            self.subscribed = []
            self.closed = False
            self._count = 0

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            self.closed = True

        async def subscribe_scrips(self, tokens):
            self.subscribed.extend(tokens)

        def __aiter__(self):
            return self

        async def __anext__(self):
            if self._count < self.fail_after_ticks:
                self._count += 1
                return {
                    "instrument_token": "2885",
                    "exchange_segment": "nse_cm",
                    "last_traded_price": 1320.0 + self._count,
                    "last_update_time": int(time.time()),
                }
            raise ConnectionError("Simulated WebSocket drop")

        async def close(self):
            self.closed = True

    created_streams = []
    fake_client = OfficialSdk3014FakeClient()

    def make_ws(**kwargs):
        s = FakeStream(fail_after_ticks=1)
        created_streams.append(s)
        return s

    fake_client.create_websocket = make_ws
    provider = KotakNeoMarketDataProvider(consumer_key="ck", client_factory=lambda **kw: fake_client)
    provider.login_totp(totp="123456", mobile_number="9999999999", ucc="UCC1", mpin="1234")

    # max_reconnect_attempts=2 -> 1 initial connection + 2 reconnects = 3 total connections, then stop!
    sfeed = KotakSFeedClient(provider, reconnect_delay=0.2, max_reconnect_attempts=2)
    ticks = []
    asyncio.run(sfeed.stream_symbols(["RELIANCE"], on_tick=lambda r: ticks.append(r)))

    assert len(created_streams) == 3
    assert sfeed.reconnect_count == 2
    assert len(ticks) == 3
    assert all(len(s.subscribed) == 1 for s in created_streams)
    assert not sfeed.connected

    # Verify stop() halts streaming cleanly
    created_streams.clear()
    sfeed2 = KotakSFeedClient(provider, reconnect_delay=0.2, max_reconnect_attempts=5)

    async def run_and_stop():
        task = asyncio.create_task(
            sfeed2.stream_symbols(["RELIANCE"], on_tick=lambda r: sfeed2.stop())
        )
        await task

    asyncio.run(run_and_stop())
    assert len(created_streams) == 1
    assert sfeed2.reconnect_count == 0
    assert not sfeed2.connected


def test_2fa_login_never_leaks_secrets():
    fake = OfficialSdk3014FakeClient()
    provider = KotakNeoMarketDataProvider(
        consumer_key="secret-ck-value",
        client_factory=lambda **kw: fake,
    )
    res = provider.login_totp(
        totp="123456",
        mobile_number="+919999999999",
        ucc="UCC99",
        mpin="654321",
    )
    assert res["ok"] is True
    assert "secret-ck-value" not in str(res)
    assert "654321" not in str(res)
    assert "123456" not in str(res)

    failover = MarketDataFailoverManager(kotak=provider)
    diag = run_broker_diagnostics(failover, attempt_kotak_login=False)
    assert diag["paper_only"] is True
    assert diag["live_order_endpoints_blocked"] is True
    assert "secret-ck-value" not in str(diag)


def test_kotak_to_upstox_failover_and_strict_status_labels():
    failing_kotak = KotakNeoMarketDataProvider(
        consumer_key="ck",
        client_factory=lambda **kw: OfficialSdk3014FakeClient(fail_quotes=True),
        max_retries=0,
    )
    mock_http = MagicMock()
    mock_resp = MagicMock()
    mock_resp.json.return_value = {
        "status": "success",
        "data": {"NSE_EQ:RELIANCE": {"last_price": 1330.0, "volume": 80000}},
    }
    mock_resp.raise_for_status.return_value = None
    mock_http.get.return_value = mock_resp

    upstox = UpstoxMarketDataProvider(access_token="upstox-tok", http_client=mock_http)
    failover = MarketDataFailoverManager(kotak=failing_kotak, upstox=upstox)

    q = failover.get_quote("RELIANCE")
    assert q.source == "UPSTOX_API"
    assert q.status == DataStatus.LIVE
    assert q.ltp == 1330.0
    assert any(e["from"] == "KOTAK_NEO_API" for e in failover.failover_events)


def test_strict_paper_only_ast_safety_on_kotak_provider():
    assert RISK_POLICY.EXECUTION_MODE == "PAPER_ONLY"
    src = Path("app/data/kotak_neo_provider.py").read_text()
    tree = ast.parse(src)
    forbidden = {
        "place_order",
        "modify_order",
        "cancel_order",
        "placeOrder",
        "order_placing",
        "order_cancelling",
        "quick_modification",
    }
    called = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert called.intersection(forbidden) == set()


def test_expiries_api_endpoint():
    client = TestClient(app)
    resp = client.get(
        "/api/market/expiries/NIFTY",
        headers={"X-Stockyari-API-Key": "stockyari-v3-dev-key"},
    )
    assert resp.status_code == 200
    assert "expiries" in resp.json()
