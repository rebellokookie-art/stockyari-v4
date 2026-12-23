import math
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import List, Optional, Dict, Any

class DataStatus(str, Enum):
    LIVE = "LIVE"
    DELAYED = "DELAYED"
    CACHED = "CACHED"
    SAMPLE = "SAMPLE"
    INVALID = "INVALID"
    UNAVAILABLE = "UNAVAILABLE"

class AssetType(str, Enum):
    EQUITY_INTRADAY = "EQUITY_INTRADAY"
    OPTIONS = "OPTIONS"
    EQUITY_SWING = "EQUITY_SWING"

class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"

class MarketRegime(str, Enum):
    STRONG_BULLISH = "STRONG_BULLISH"
    WEAK_BULLISH = "WEAK_BULLISH"
    STRONG_BEARISH = "STRONG_BEARISH"
    WEAK_BEARISH = "WEAK_BEARISH"
    SIDEWAYS = "SIDEWAYS"
    HIGH_VOLATILITY = "HIGH_VOLATILITY"
    LOW_VOLATILITY = "LOW_VOLATILITY"
    EVENT_DRIVEN = "EVENT_DRIVEN"
    UNCERTAIN = "UNCERTAIN"

@dataclass
class MarketDataRecord:
    symbol: str
    ltp: float
    source: str
    exchange_timestamp: datetime
    received_timestamp: datetime
    status: DataStatus
    bid: Optional[float] = None
    ask: Optional[float] = None
    volume: int = 0
    bid_qty: int = 0
    ask_qty: int = 0
    depth_bids: List[Dict[str, Any]] = field(default_factory=list)
    depth_asks: List[Dict[str, Any]] = field(default_factory=list)
    last_updated_at: Optional[datetime] = None
    change_pct: Optional[float] = None
    ohlc: Optional[Dict[str, float]] = None
    high_52w: Optional[float] = None
    low_52w: Optional[float] = None

    def executable_at(self, symbol: str, now: datetime, max_age: float) -> bool:
        try:
            age = (now - self.exchange_timestamp).total_seconds()
            return (self.symbol.upper() == symbol.upper() and math.isfinite(self.ltp)
                    and self.ltp > 0 and self.status in (DataStatus.LIVE, DataStatus.DELAYED)
                    and 0 <= age <= max_age and self.delay_seconds <= max_age)
        except (TypeError, ValueError, AttributeError):
            return False

    @property
    def delay_seconds(self) -> float:
        return max(0.0, (self.received_timestamp - self.exchange_timestamp).total_seconds())

@dataclass
class OptionLeg:
    symbol: str
    strike: float
    option_type: str  # CE or PE
    side: Side
    premium: float
    lots: int
    lot_size: int

@dataclass
class TradeProposal:
    proposal_id: str
    symbol: str
    asset_type: AssetType
    side: Side
    strategy_name: str
    entry_price: float
    stop_loss: float
    target_price: float
    proposed_risk: float
    market_regime: MarketRegime
    reasoning: str
    catalyst_risk: str = "LOW"
    risk_flags: List[str] = field(default_factory=list)
    option_legs: List[OptionLeg] = field(default_factory=list)
    max_theoretical_loss: Optional[float] = None
    lot_size: int = 1
    tick_size: float = 0.05
    target_2: Optional[float] = None
    trade_context: Dict[str, Any] = field(default_factory=dict)

@dataclass
class RiskValidationResult:
    approved: bool
    reason: str
    approved_quantity: int = 0
    allocated_risk: float = 0.0
    estimated_charges: float = 0.0
    warnings: List[str] = field(default_factory=list)
