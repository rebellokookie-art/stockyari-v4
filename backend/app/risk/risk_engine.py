"""Deterministic risk engine for StockYari V5 (PAPER_ONLY).

This module is the FINAL authority on whether a paper trade may open.
No AI output can bypass it. It performs no network or broker calls.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from enum import Enum
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

from app.config import RISK_POLICY

IST = ZoneInfo("Asia/Kolkata")
log = logging.getLogger("stockyari.risk")

# --- Constants sourced from central RISK_POLICY (DeterministicRiskEngine in engine.py is runtime authority) ---
PAPER_ONLY = (RISK_POLICY.EXECUTION_MODE == "PAPER_ONLY")  # hard guard, read by execution gateway
DAILY_RISK_BUDGET = RISK_POLICY.COMBINED_INTRADAY_OPTIONS_DAILY_RISK  # combined intraday + options
DAILY_WARNING = RISK_POLICY.DAILY_LOSS_WARNING_THRESHOLD
DAILY_LOSS_LOCK = RISK_POLICY.COMBINED_INTRADAY_OPTIONS_DAILY_RISK  # realized loss that locks the day
SWING_MAX_RISK_PER_TRADE = RISK_POLICY.SWING_MAX_RISK_PER_TRADE
NO_NEW_ENTRY_TIME = RISK_POLICY.INTRADAY_ENTRY_CUTOFF  # stop new intraday/options entries
SQUARE_OFF_TIME = RISK_POLICY.INTRADAY_FORCE_SQUAREOFF  # force-close intraday/options
MAX_DATA_AGE_SECONDS = RISK_POLICY.MAX_DATA_STALENESS_SECONDS  # quotes older than this are stale


class Bucket(str, Enum):
    INTRADAY = "INTRADAY"
    OPTIONS = "OPTIONS"
    SWING = "SWING"


class Decision(str, Enum):
    ALLOW = "ALLOW"
    REJECT = "REJECT"


@dataclass
class TradeProposal:
    client_order_id: str  # idempotency key; prevents duplicates
    symbol: str
    bucket: Bucket
    qty: int
    entry_price: float
    stop_price: float  # used to derive max loss
    max_loss: float  # risk amount in INR for this trade
    quote_ts: datetime  # exchange timestamp of the quote used
    data_status: str  # LIVE / DELAYED / CACHED / SAMPLE


@dataclass
class RiskState:
    """Persisted to DB; restored on worker restart (section 8)."""
    trade_date: str  # 'YYYY-MM-DD' IST
    realized_loss: float = 0.0  # cumulative, >=0
    reserved_risk: float = 0.0  # open intraday+options
    swing_open_exposure: float = 0.0  # open swing risk
    open_reservations: Dict[str, float] = field(default_factory=dict)  # coid->risk
    seen_order_ids: List[str] = field(default_factory=list)
    locked: bool = False  # daily loss lock tripped
    audit: List[dict] = field(default_factory=list)


@dataclass
class RiskResult:
    decision: Decision
    reason: str
    daily_used: float = 0.0
    daily_remaining: float = 0.0
    warning: bool = False


class RiskEngine:
    def __init__(self, state: RiskState):
        self.s = state

    # -- helpers ----------------------------------------------------------
    def _now(self, now: Optional[datetime]) -> datetime:
        return (now or datetime.now(IST)).astimezone(IST)

    def _log(self, kind: str, **data) -> None:
        entry = {"ts": datetime.now(IST).isoformat(), "kind": kind, **data}
        self.s.audit.append(entry)
        log.info("risk.%s %s", kind, data)

    @property
    def daily_used(self) -> float:
        # Combined bucket = realized losses + risk reserved on open positions.
        # Profits are intentionally NOT subtracted (never replenish).
        return round(self.s.realized_loss + self.s.reserved_risk, 2)

    @property
    def daily_remaining(self) -> float:
        return round(max(0.0, DAILY_RISK_BUDGET - self.daily_used), 2)

    # -- core decision ----------------------------------------------------
    def can_open(self, p: TradeProposal, now: Optional[datetime] = None) -> RiskResult:
        now = self._now(now)

        # 0. Paper-only guard (belt and braces).
        if not PAPER_ONLY:
            return self._reject(p, "PAPER_ONLY disabled — refusing to proceed")

        # 1. Validate proposal.
        if p.qty <= 0 or p.max_loss <= 0 or p.entry_price <= 0:
            return self._reject(p, "Invalid proposal (qty/price/max_loss)")

        # 2. Reject stale or non-live data for intraday/options signals.
        age = (now - p.quote_ts.astimezone(IST)).total_seconds()
        if age > MAX_DATA_AGE_SECONDS or age < 0:
            return self._reject(p, f"Stale quote ({age:.0f}s old)")
        if p.data_status not in ("LIVE", "DELAYED"):
            return self._reject(p, f"Data status {p.data_status} not tradable")

        # 3. Duplicate prevention (idempotency).
        if p.client_order_id in self.s.seen_order_ids:
            return self._reject(p, "Duplicate client_order_id")

        # 4. Bucket-specific rules.
        if p.bucket == Bucket.SWING:
            return self._check_swing(p)
        return self._check_intraday_options(p, now)

    def _check_intraday_options(self, p: TradeProposal, now: datetime) -> RiskResult:
        # Time windows.
        if now.time() >= SQUARE_OFF_TIME:
            return self._reject(p, "After 15:00 square-off window")
        if now.time() >= NO_NEW_ENTRY_TIME:
            return self._reject(p, "After 14:50 — no new intraday/options entries")

        # Hard loss lock.
        if self.s.locked or self.s.realized_loss >= DAILY_LOSS_LOCK:
            self.s.locked = True
            return self._reject(p, "Daily loss lock active (₹3,000)")

        # Budget check: used + this trade's risk must stay within ₹3,000.
        projected = self.daily_used + p.max_loss
        if projected > DAILY_RISK_BUDGET:
            return self._reject(
                p, f"Exceeds daily budget (would use ₹{projected:.0f} of ₹3,000)"
            )

        # Reserve risk and accept.
        self.s.reserved_risk = round(self.s.reserved_risk + p.max_loss, 2)
        self.s.open_reservations[p.client_order_id] = p.max_loss
        self.s.seen_order_ids.append(p.client_order_id)
        warn = self.daily_used >= DAILY_WARNING
        self._log("allow", coid=p.client_order_id, bucket=p.bucket.value,
                  risk=p.max_loss, daily_used=self.daily_used, warning=warn)
        return RiskResult(Decision.ALLOW, "Allowed", self.daily_used,
                          self.daily_remaining, warn)

    def _check_swing(self, p: TradeProposal) -> RiskResult:
        if p.max_loss > SWING_MAX_RISK_PER_TRADE:
            return self._reject(p, f"Swing risk ₹{p.max_loss:.0f} > ₹3,000/trade")
        self.s.swing_open_exposure = round(self.s.swing_open_exposure + p.max_loss, 2)
        self.s.open_reservations[p.client_order_id] = p.max_loss
        self.s.seen_order_ids.append(p.client_order_id)
        self._log("allow_swing", coid=p.client_order_id, risk=p.max_loss,
                  swing_exposure=self.s.swing_open_exposure)
        return RiskResult(Decision.ALLOW, "Swing allowed",
                          self.daily_used, self.daily_remaining)

    # -- closing / settlement --------------------------------------------
    def on_close(self, client_order_id: str, bucket: Bucket,
                 realized_pnl: float) -> None:
        """Release the reservation and record realized P&L.

        realized_pnl: positive = profit, negative = loss.
        Only losses add to realized_loss; profits never replenish the budget.
        """
        reserved = self.s.open_reservations.pop(client_order_id, 0.0)
        if bucket == Bucket.SWING:
            self.s.swing_open_exposure = round(
                max(0.0, self.s.swing_open_exposure - reserved), 2)
        else:
            self.s.reserved_risk = round(max(0.0, self.s.reserved_risk - reserved), 2)
            if realized_pnl < 0:
                self.s.realized_loss = round(self.s.realized_loss + abs(realized_pnl), 2)
                if self.s.realized_loss >= DAILY_LOSS_LOCK:
                    self.s.locked = True
                    self._log("loss_lock", realized_loss=self.s.realized_loss)
        self._log("close", coid=client_order_id, bucket=bucket.value, pnl=realized_pnl)

    def must_square_off(self, now: Optional[datetime] = None) -> bool:
        return self._now(now).time() >= SQUARE_OFF_TIME

    def _reject(self, p: TradeProposal, reason: str) -> RiskResult:
        self._log("reject", coid=p.client_order_id, reason=reason)
        return RiskResult(Decision.REJECT, reason, self.daily_used,
                          self.daily_remaining)
