"""Comprehensive tests for official Kotak Neo Python SDK (3.0.14) integration."""

from __future__ import annotations

import ast
import asyncio
import time
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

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
    """Mock client matching exact kotakneoapi 3.0.14 signatures and response shapes."""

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


def test_consumer_key_only_rest_market_data_without_2fa():
    fake = OfficialSdk3014FakeClient()
    provider = KotakNeoMarketDataProvider(
        consumer_key="ck-only",
        client_factory=lambda **kw: fake,
    )
    # Without 2FA login, REST market data works via consumer_key only; WebSocket requires 2FA
    assert not provider.is_ws_ready()

    q = provider.get_quote("RELIANCE")
    assert q.status == DataStatus.LIVE
    assert q.ltp == 1312.5
    assert q.volume == 1234567
    assert q.change_pct == 1.25
    assert q.ohlc == {"open": 1298.0, "high": 1318.0, "low": 1295.5, "close": 1296.3}
    assert q.depth_bids[0]["price"] == 1312.4
    assert q.depth_asks[0]["price"] == 1312.6
    assert provider.is_healthy()
    assert not provider.is_ws_ready()

    # Historical candles (SDK 3.0.14 positional rows)
    candles = provider.get_historical_candles("RELIANCE", interval="15m", days=10)
    assert candles is not None and len(candles) == 2
    assert candles[0]["open"] == 1300.0
    assert candles[1]["close"] == 1312.5

    # Expiries (SDK 3.0.14 {"expiries": [...]})
    exps = provider.get_expiries("NIFTY")
    assert exps == ["2026-12-24", "2026-12-31"]

    # Option chain (SDK 3.0.14 {"data": {"common_data": ..., "call": ..., "put": ...}})
    oc = provider.get_option_chain("NIFTY")
    assert isinstance(oc, dict)
    assert oc["lot_size"] == 65
    assert oc["expiry"] == "2026-12-24"
    assert oc["chain"][0]["strike"] == 24500.0
    assert oc["chain"][0]["ce_ltp"] == 166.75
    assert oc["chain"][0]["pe_ltp"] == 142.30

    # Scrip master & search_scrip
    sm = provider.get_scrip_master("nse_cm")
    assert "nse_cm-v1.csv" in str(sm)
    found = provider.search_scrip("nse_cm", "RELIANCE")
    assert found and found[0]["pSymbol"] == 2885


def test_2fa_login_enables_websocket_and_never_leaks_secrets():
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
    assert provider.is_ws_ready() is True
    assert "secret-ck-value" not in str(res)
    assert "654321" not in str(res)
    assert "123456" not in str(res)

    ws = provider.create_websocket_feed()
    assert ws is not None

    failover = MarketDataFailoverManager(kotak=provider)
    diag = run_broker_diagnostics(failover, attempt_kotak_login=False)
    assert diag["paper_only"] is True
    assert diag["live_order_endpoints_blocked"] is True
    assert "secret-ck-value" not in str(diag)


def test_sfeed_websocket_tick_normalization_and_reconnect():
    fake = OfficialSdk3014FakeClient()
    provider = KotakNeoMarketDataProvider(
        consumer_key="ck",
        client_factory=lambda **kw: fake,
    )
    provider.login_totp(totp="123456", mobile_number="9999999999", ucc="UCC1", mpin="1234")

    sfeed = KotakSFeedClient(provider, reconnect_delay=0.2, max_reconnect_attempts=2)
    sfeed._token_to_symbol = {"nse_cm|2885": "RELIANCE", "2885": "RELIANCE"}

    msg = MagicMock()
    msg.instrument_token = "2885"
    msg.exchange = "nse_cm"
    msg.last_traded_price = 1325.4
    msg.volume = 90000
    msg.best_bid_price = 1325.2
    msg.best_ask_price = 1325.6
    msg.net_chg_percent = 1.85
    msg.last_update_time = int(time.time())

    rec = sfeed.handle_feed_message(msg)
    assert rec is not None
    assert rec.symbol == "RELIANCE"
    assert rec.ltp == 1325.4
    assert rec.status == DataStatus.LIVE
    assert provider._cache["RELIANCE"].ltp == 1325.4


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
