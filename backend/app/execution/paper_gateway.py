"""Internal Paper Execution Simulator for StockYari V5 (PAPER_ONLY).

- Permanently enforces PAPER_ONLY: rejects any non-paper / live order attempt.
- Prevents duplicate orders via proposal_id idempotency.
- Simulates realistic fills: bid/ask spread, slippage, partial fills, liquidity caps,
  latency, market gaps, and stop-loss gap slippage (never assumes perfect fills at LTP).
- Handles multi-leg option partial-fill recovery (flattens unintended naked legs).
- Enforces 15:00 IST intraday square-off while preserving Swing positions.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from uuid import uuid4
from typing import Any, Dict, List, Optional, Set
from app.config import RISK_POLICY
from app.models.schemas import AssetType, Side, TradeProposal
from app.portfolio.india_charges import calculate_indian_charges


@dataclass
class PaperOrder:
    order_id: str
    proposal_id: str
    symbol: str
    asset_type: AssetType
    side: Side
    quantity: int
    fill_price: float
    stop_loss: float
    target_price: float
    status: str  # FILLED, PARTIAL_FILL, REJECTED, SQUARED_OFF, RECOVERED_FLAT
    timestamp: datetime
    requested_quantity: int = 0
    slippage_bps: float = 0.0
    latency_ms: float = 45.0
    estimated_charges: float = 0.0
    rejection_reason: str = ""
    execution_mode: str = "PAPER_ONLY"


class PaperExecutionGateway:
    """Strict PAPER_ONLY execution simulator with realistic microstructure friction."""

    def __init__(self):
        self.seen_proposal_ids: Set[str] = set()
        self.orders: List[PaperOrder] = []
        self.open_positions: Dict[str, PaperOrder] = {}

    @staticmethod
    def assert_paper_only(execution_mode: str = "PAPER_ONLY", allow_live: bool = False) -> None:
        if RISK_POLICY.EXECUTION_MODE != "PAPER_ONLY":
            raise PermissionError("Execution blocked: RISK_POLICY.EXECUTION_MODE is not PAPER_ONLY.")
        if allow_live or str(execution_mode).upper() != "PAPER_ONLY":
            raise PermissionError(f"Non-paper execution request rejected (mode={execution_mode}, allow_live={allow_live}).")

    @staticmethod
    def compute_realistic_fill(
        side: Side,
        ref_price: float,
        requested_qty: int,
        bid: Optional[float] = None,
        ask: Optional[float] = None,
        bar_volume: Optional[int] = None,
        atr_pct: float = 0.008,
        gap_pct: float = 0.0,
        max_participation: float = 0.05,
    ) -> Dict[str, Any]:
        """Models spread crossing, volatility slippage, liquidity-capped partial fills, and gaps."""
        if ref_price <= 0 or requested_qty <= 0:
            return {"status": "REJECTED", "reason": "Invalid price or quantity", "filled_qty": 0, "fill_price": 0.0, "slippage_bps": 0.0}

        if bar_volume is not None and bar_volume <= 0:
            return {"status": "REJECTED", "reason": "Zero market liquidity", "filled_qty": 0, "fill_price": 0.0, "slippage_bps": 0.0}

        filled_qty = requested_qty
        status = "FILLED"
        if bar_volume is not None and bar_volume > 0:
            max_fill = max(1, int(bar_volume * max_participation))
            if requested_qty > max_fill:
                filled_qty = max_fill
                status = "PARTIAL_FILL"

        # Base price: cross bid/ask spread when L1 quotes exist
        base_px = ref_price
        if side == Side.BUY and ask and ask > 0:
            base_px = max(ref_price, ask)
        elif side == Side.SELL and bid and bid > 0:
            base_px = min(ref_price, bid)

        # Apply market gap + volatility impact slippage
        impact_pct = min(0.004, max(0.0003, atr_pct * 0.06))
        if side == Side.BUY:
            fill_px = base_px * (1.0 + impact_pct + max(0.0, gap_pct))
        else:
            fill_px = base_px * (1.0 - impact_pct - max(0.0, -gap_pct))

        fill_px = round(max(0.05, fill_px), 2)
        slippage_bps = round(abs(fill_px - ref_price) / ref_price * 10000.0, 2)
        latency_ms = round(35.0 + min(250.0, (filled_qty / 100.0) * 2.5), 1)
        return {
            "status": status,
            "reason": "",
            "filled_qty": filled_qty,
            "fill_price": fill_px,
            "slippage_bps": slippage_bps,
            "latency_ms": latency_ms,
        }

    @staticmethod
    def simulate_stop_exit(side: Side, stop_loss: float, bar_open: float, bar_low: float, bar_high: float, atr_pct: float = 0.008) -> Optional[float]:
        """Simulates realistic stop-loss execution including overnight/intraday gap-throughs."""
        slip = min(0.005, max(0.0005, atr_pct * 0.08))
        if side == Side.BUY:
            if bar_open <= stop_loss:
                return round(bar_open * (1.0 - slip), 2)
            if bar_low <= stop_loss:
                return round(stop_loss * (1.0 - slip), 2)
        else:
            if bar_open >= stop_loss:
                return round(bar_open * (1.0 + slip), 2)
            if bar_high >= stop_loss:
                return round(stop_loss * (1.0 + slip), 2)
        return None

    def execute_paper_order(
        self,
        proposal: TradeProposal,
        approved_qty: int,
        now_ist: datetime,
        simulate_partial_leg_failure: bool = False,
        execution_mode: str = "PAPER_ONLY",
        allow_live: bool = False,
        market_quote: Optional[Dict[str, Any]] = None,
        realistic_simulation: bool = False,
        displayed_qty: Optional[int] = None,
    ) -> PaperOrder:
        self.assert_paper_only(execution_mode=execution_mode, allow_live=allow_live)

        if proposal.proposal_id in self.seen_proposal_ids:
            raise ValueError(f"Duplicate order blocked for proposal_id={proposal.proposal_id}")
        self.seen_proposal_ids.add(proposal.proposal_id)

        # Partial-fill protection for multi-leg option spreads
        if proposal.asset_type == AssetType.OPTIONS and len(proposal.option_legs) > 1 and simulate_partial_leg_failure:
            recovered = PaperOrder(
                order_id=f"PAPER-REC-{uuid4().hex}",
                proposal_id=proposal.proposal_id,
                symbol=proposal.symbol,
                asset_type=proposal.asset_type,
                side=proposal.side,
                quantity=0,
                requested_quantity=approved_qty,
                fill_price=proposal.entry_price,
                stop_loss=proposal.stop_loss,
                target_price=proposal.target_price,
                status="RECOVERED_FLAT",
                timestamp=now_ist,
            )
            self.orders.append(recovered)
            return recovered

        fill_px = proposal.entry_price
        fill_qty = approved_qty
        status = "FILLED"
        slip_bps = 0.0
        latency_ms = 42.0
        rej_reason = ""

        if realistic_simulation or market_quote:
            mq = market_quote or {}
            sim = self.compute_realistic_fill(
                side=proposal.side,
                ref_price=proposal.entry_price,
                requested_qty=approved_qty,
                bid=mq.get("bid"),
                ask=mq.get("ask"),
                bar_volume=mq.get("volume"),
                atr_pct=float(mq.get("atr_pct") or 0.008),
                gap_pct=float(mq.get("gap_pct") or 0.0),
            )
            status = sim["status"]
            fill_qty = sim["filled_qty"]
            fill_px = sim["fill_price"]
            slip_bps = sim["slippage_bps"]
            latency_ms = sim.get("latency_ms", 42.0)
            rej_reason = sim.get("reason", "")

        # Immediate-or-cancel: never assume liquidity beyond displayed depth.
        if displayed_qty is not None and displayed_qty <= 0:
            fill_qty = 0
            status = "REJECTED"
            rej_reason = rej_reason or "Zero displayed liquidity at best quote."
        elif displayed_qty is not None and 0 < displayed_qty < fill_qty:
            fill_qty = displayed_qty
            status = "PARTIAL_FILL"

        charges_info = calculate_indian_charges(
            proposal.asset_type.value,
            fill_px * max(0, fill_qty),
            proposal.target_price * max(0, fill_qty),
        )
        est_charges = (
            charges_info["total_charges"]
            if (realistic_simulation or market_quote)
            else charges_info["total_cost_with_slippage"]
        )

        order = PaperOrder(
            order_id=f"PAPER-{uuid4().hex}",
            proposal_id=proposal.proposal_id,
            symbol=proposal.symbol,
            asset_type=proposal.asset_type,
            side=proposal.side,
            quantity=fill_qty,
            requested_quantity=approved_qty,
            fill_price=fill_px,
            stop_loss=proposal.stop_loss,
            target_price=proposal.target_price,
            status=status,
            timestamp=now_ist,
            slippage_bps=slip_bps,
            latency_ms=latency_ms,
            estimated_charges=est_charges,
            rejection_reason=rej_reason,
        )
        self.orders.append(order)
        if status in ("FILLED", "PARTIAL_FILL") and fill_qty > 0:
            self.open_positions[order.order_id] = order
        return order

    def force_intraday_squareoff(self, now_ist: datetime) -> List[str]:
        """Closes Intraday & Options positions at 15:00 IST; preserves Swing positions."""
        if now_ist.time() < RISK_POLICY.INTRADAY_FORCE_SQUAREOFF:
            return []
        closed_ids = []
        for oid, pos in list(self.open_positions.items()):
            if pos.asset_type in (AssetType.EQUITY_INTRADAY, AssetType.OPTIONS):
                pos.status = "SQUARED_OFF"
                closed_ids.append(oid)
                del self.open_positions[oid]
        return closed_ids
