from abc import ABC, abstractmethod
from datetime import datetime
from typing import Dict
from zoneinfo import ZoneInfo
from app.models.schemas import DataStatus, MarketDataRecord

IST = ZoneInfo("Asia/Kolkata")


class MarketDataProvider(ABC):
    @abstractmethod
    def provider_name(self) -> str:
        pass

    @abstractmethod
    def get_quote(self, symbol: str) -> MarketDataRecord:
        pass

class DemoMarketDataProvider(MarketDataProvider):
    """Clearly labelled DEMO mode provider when live broker credentials are absent."""
    DEMO_PRICES = {"NIFTY": 24520.0, "BANKNIFTY": 52180.0, "RELIANCE": 1302.5, "TATAMOTORS": 942.0, "TRENT": 6850.0}

    def provider_name(self) -> str:
        return "DEMO_MODE_SIMULATOR"

    def get_quote(self, symbol: str) -> MarketDataRecord:
        now = datetime.now(IST)
        return MarketDataRecord(
            symbol=symbol,
            ltp=self.DEMO_PRICES.get(symbol, 100.0),
            source="DEMO_MODE_SIMULATOR",
            exchange_timestamp=now,
            received_timestamp=now,
            status=DataStatus.SAMPLE,  # Explicitly marked SAMPLE so live-data gate knows it is demo
        )

class KotakNeoDataAdapter(MarketDataProvider):
    """Official Kotak Neo Trade API adapter (requires TOTP + Static IP + access token)."""
    def __init__(self, access_token: str = ""):
        self.access_token = access_token

    def provider_name(self) -> str:
        return "KOTAK_NEO_API"

    def get_quote(self, symbol: str) -> MarketDataRecord:
        now = datetime.now(IST)
        if not self.access_token:
            return MarketDataRecord(symbol, 0.0, self.provider_name(), now, now, DataStatus.INVALID)
        raise NotImplementedError("Configure live Kotak Neo TOTP session in cloud environment.")

class UpstoxDataAdapter(MarketDataProvider):
    """Official Upstox v2/v3 API adapter (requires OAuth access token)."""
    def __init__(self, access_token: str = ""):
        self.access_token = access_token

    def provider_name(self) -> str:
        return "UPSTOX_API"

    def get_quote(self, symbol: str) -> MarketDataRecord:
        now = datetime.now(IST)
        if not self.access_token:
            return MarketDataRecord(symbol, 0.0, self.provider_name(), now, now, DataStatus.INVALID)
        raise NotImplementedError("Configure live Upstox OAuth token in cloud environment.")

class ZerodhaKiteDataAdapter(MarketDataProvider):
    """Official Zerodha Kite Connect API adapter (Connect plan Rs 500/mo or Developer Credits)."""
    def __init__(self, api_key: str = "", access_token: str = ""):
        self.api_key = api_key
        self.access_token = access_token

    def provider_name(self) -> str:
        return "ZERODHA_KITE_CONNECT"

    def get_quote(self, symbol: str) -> MarketDataRecord:
        now = datetime.now(IST)
        if not self.api_key or not self.access_token:
            return MarketDataRecord(symbol, 0.0, self.provider_name(), now, now, DataStatus.INVALID)
        raise NotImplementedError("Configure live Zerodha Kite Connect session in cloud environment.")
