"""Integration tests for StockYari V5 completed integrations:
1. Kotak Neo SFeedBridge sync/async streaming
2. Upstox API v3 WebSocket feed (authorize, binary subscribe, live_feed decoding, crossed bid/ask)
3. MarketDataValidator & cross-provider reconciliation in MarketDataFailoverManager
4. Telegram agent-signal, partial-exit, emergency-stop, and secret-redacted alerts
5. Official 2027 NSE/BSE holiday calendar, special sessions, and /api/market/calendar
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import httpx
from fastapi.testclient import TestClient

os.environ.setdefault("STOCKYARI_ENV", "development")

from app.alerts.telegram import TelegramNotifier
from app.data.failover_manager import MarketDataFailoverManager
from app.data.kotak_neo_provider import KotakNeoMarketDataProvider, KotakSFeedBridge
from app.data.upstox_provider import UpstoxFeedV3Client, UpstoxMarketDataProvider
from app.main import app
from app.models.schemas import DataStatus, MarketDataRecord
from app.portfolio.ledger_store import PersistentLedgerStore
from app.security import get_api_secret
from app.worker import is_nse_market_hours

IST = ZoneInfo("Asia/Kolkata")


def _headers():
    return {"X-Stockyari-API-Key": get_api_secret()}


def test_upstox_v3_feed_client_subscribe_and_decode():
    provider = UpstoxMarketDataProvider(access_token="upstox-test-token")
    client = UpstoxFeedV3Client(provider)
    keys = client._build_instrument_keys(["NIFTY", "RELIANCE"])
    assert "NSE_INDEX|Nifty 50" in keys

    frame = json.loads(client.build_subscribe_frame(keys, mode="full").decode("utf-8"))
    assert frame["method"] == "sub"
    assert frame["data"]["mode"] == "full"
    assert "NSE_INDEX|Nifty 50" in frame["data"]["instrumentKeys"]

    now_ms = str(int(datetime.now(IST).timestamp() * 1000))
    tick = {
        "type": "live_feed",
        "currentTs": now_ms,
        "feeds": {
            "NSE_INDEX|Nifty 50": {
                "fullFeed": {
                    "indexFF": {
                        "ltpc": {"ltp": 24615.5, "ltt": now_ms, "ltq": "0", "cp": 24500.0},
                    }
                }
            }
        },
    }
    records = client.handle_feed_message(json.dumps(tick))
    assert len(records) == 1
    assert records[0].symbol == "NIFTY"
    assert records[0].ltp == 24615.5
    assert records[0].status == DataStatus.LIVE
    assert provider._cache["NIFTY"].ltp == 24615.5


def test_upstox_rejects_crossed_bid_ask_and_supports_1h_v3_candles():
    now_ms = str(int(datetime.now(IST).timestamp() * 1000))

    def handler(request: httpx.Request) -> httpx.Response:
        if "/market-quote/quotes" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "NSE_EQ:RELIANCE": {
                            "instrument_token": "NSE_EQ|INE002A01018",
                            "last_price": 1300.0,
                            "last_trade_time": now_ms,
                            "depth": {
                                "buy": [{"price": 1305.0, "quantity": 100}],
                                "sell": [{"price": 1301.0, "quantity": 100}],
                            },
                        }
                    },
                },
            )
        if "/v3/historical-candle/" in str(request.url):
            assert "/hours/1" in str(request.url)
            return httpx.Response(
                200,
                json={"status": "success", "data": {"candles": [["2026-12-22T10:15:00+05:30", 1295, 1302, 1294, 1300, 50000]]}},
            )
        if "/v3/feed/market-data-feed/authorize" in str(request.url):
            return httpx.Response(200, json={"status": "success", "data": {"authorized_redirect_uri": "wss://ws.upstox.test/v3"}})
        return httpx.Response(404)

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = UpstoxMarketDataProvider(access_token="tok", http_client=http_client)
    q = provider.get_quote("RELIANCE")
    assert q.status == DataStatus.UNAVAILABLE
    assert provider.is_healthy() is True  # SymbolUnavailable does not trip circuit breaker

    candles = provider.get_historical_candles("RELIANCE", interval="60minute", days=5)
    assert candles is not None and len(candles) == 1 and candles[0]["close"] == 1300.0
    assert provider.get_authorized_ws_url() == "wss://ws.upstox.test/v3"


def test_failover_validator_reconciliation_and_stream_fallback():
    now = datetime.now(IST)
    kotak = KotakNeoMarketDataProvider(consumer_key="ck")
    kotak.rest_ready = True
    kotak.get_quote = MagicMock(
        return_value=MarketDataRecord(
            symbol="NIFTY",
            ltp=24600.0,
            source="KOTAK_NEO_API",
            exchange_timestamp=now,
            received_timestamp=now,
            status=DataStatus.LIVE,
            bid=24599.0,
            ask=24601.0,
        )
    )
    upstox = UpstoxMarketDataProvider(access_token="tok")
    upstox.get_quote = MagicMock(
        return_value=MarketDataRecord(
            symbol="NIFTY",
            ltp=24610.0,
            source="UPSTOX_API",
            exchange_timestamp=now,
            received_timestamp=now,
            status=DataStatus.LIVE,
            bid=24609.0,
            ask=24611.0,
        )
    )
    fm = MarketDataFailoverManager(kotak=kotak, upstox=upstox)
    rec = fm.reconcile_quote("NIFTY")
    assert rec is not None and rec["reconciled"] is True

    # Corrupt OHLC candles (high < low) are rejected by MarketDataValidator inside failover
    kotak.get_historical_candles = MagicMock(
        return_value=[{"ts": now.isoformat(), "open": 100.0, "high": 95.0, "low": 105.0, "close": 100.0, "volume": 1000}]
    )
    upstox.get_historical_candles = MagicMock(
        return_value=[{"ts": now.isoformat(), "open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0, "volume": 1000}]
    )
    hist = fm.get_historical_candles("NIFTY", interval="15m", days=2)
    assert hist["provider"] == "UPSTOX_API"

    # WebSocket stream failover selects Upstox when Kotak WS is not ready (2FA inactive)
    fm.upstox_ws.start = MagicMock(return_value=True)
    assert fm.start_live_stream(["NIFTY"]) == "UPSTOX_API"
    fm.stop_live_stream()


def test_kotak_sfeed_bridge_status_and_stop():
    provider = KotakNeoMarketDataProvider(consumer_key="ck")
    bridge = KotakSFeedBridge(provider)
    assert bridge.start(["NIFTY"]) is False  # Requires session_active=True (2FA)
    assert bridge.status()["provider"] == "KOTAK_NEO_API"
    bridge.stop()


def test_telegram_agent_signal_partial_exit_emergency_stop_and_masking(tmp_path):
    sent_texts = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        sent_texts.append(body["text"])
        return httpx.Response(200, json={"ok": True})

    ledger = PersistentLedgerStore(str(tmp_path / "tg.db"))
    notifier = TelegramNotifier(
        bot_token="123456:SECRET_TOKEN_ABC",
        chat_id="-100123",
        enabled=True,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        ledger=ledger,
    )
    assert notifier.send_agent_signal_alert(
        agent_id="technical_analysis",
        agent_name="Technical Analysis Agent",
        symbol="RELIANCE",
        action="BUY",
        entry_price=1300.0,
        stop_loss=1285.0,
        target_price=1330.0,
        risk_amount=1500.0,
        reward_amount=3000.0,
        confidence=0.78,
        reasoning="EMA20/VWAP breakout",
        trade_date_hour="2026122210",
    ) is True
    # Duplicate signal in same hour is deduplicated
    assert notifier.send_agent_signal_alert(
        agent_id="technical_analysis",
        agent_name="Technical Analysis Agent",
        symbol="RELIANCE",
        action="BUY",
        entry_price=1300.0,
        stop_loss=1285.0,
        target_price=1330.0,
        risk_amount=1500.0,
        reward_amount=3000.0,
        confidence=0.78,
        reasoning="EMA20/VWAP breakout",
        trade_date_hour="2026122210",
    ) is False

    assert notifier.send_partial_exit(
        {"order_id": "ORD-1", "symbol": "RELIANCE", "side": "BUY", "entry_price": 1300.0},
        exit_qty=50,
        exit_price=1320.0,
        remaining_qty=50,
        partial_pnl={"net_pnl": 975.0, "charges": 25.0},
    ) is True
    assert notifier.send_emergency_stop("Risk breach test", "2026-12-22") is True
    assert notifier.send_connection_failure("KOTAK", "Error with 123456:SECRET_TOKEN_ABC", "2026-12-22") is True

    joined = "\n".join(sent_texts)
    assert "SECRET_TOKEN_ABC" not in joined
    assert "AGENT SIGNAL" in joined
    assert "PARTIAL TARGET BOOKED" in joined
    assert "EMERGENCY STOP ACTIVATED" in joined

    logs = ledger.get_telegram_delivery_logs(10)
    assert all("SECRET_TOKEN_ABC" not in str(row) for row in logs)


def test_market_calendar_api_and_worker_special_session(monkeypatch):
    client = TestClient(app)
    resp = client.get("/api/market/calendar", headers=_headers())
    assert resp.status_code == 200
    body = resp.json()
    assert 2027 in body["verified_years"]
    assert any(h["date"].startswith("2027-") or h["date"] == "2026-12-25" for h in body["upcoming_holidays"])

    monkeypatch.setenv(
        "NSE_SPECIAL_SESSIONS_JSON",
        json.dumps({"2027-10-29": {"name": "Diwali Muhurat Trading", "start": "18:00", "end": "19:00"}}),
    )
    assert is_nse_market_hours(datetime.fromisoformat("2027-10-29T18:30:00+05:30")) is True
    assert is_nse_market_hours(datetime.fromisoformat("2027-10-29T11:00:00+05:30")) is False
