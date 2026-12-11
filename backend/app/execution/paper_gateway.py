from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Set
from app.config import RISK_POLICY
from app.models.schemas import AssetType, Side, TradeProposal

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
    status: str  # FILLED, REJECTED, SQUARED_OFF, RECOVERED_FLAT
    timestamp: datetime

class PaperExecutionGateway:
    """
    Internal paper trading simulator.
    - Never provides a live execution route.
    - Prevents duplicate orders via proposal_id idempotency.
    - Handles multi-leg option partial-fill recovery (flattens unintended naked legs).
    - Enforces 15:00 IST intraday square-off while preserving Swing positions.
    """

    def __init__(self):
        self.seen_proposal_ids: Set[str] = set()
        self.orders: List[PaperOrder] = []
        self.open_positions: Dict[str, PaperOrder] = {}

    def execute_paper_order(self, proposal: TradeProposal, approved_qty: int, now_ist: datetime, simulate_partial_leg_failure: bool = False) -> PaperOrder:
        if RISK_POLICY.EXECUTION_MODE != "PAPER_ONLY":
            raise RuntimeError("Execution blocked: mode is not PAPER_ONLY.")

        if proposal.proposal_id in self.seen_proposal_ids:
            raise ValueError(f"Duplicate order blocked for proposal_id={proposal.proposal_id}")
        self.seen_proposal_ids.add(proposal.proposal_id)

        # Partial-fill protection for multi-leg option spreads
        if proposal.asset_type == AssetType.OPTIONS and len(proposal.option_legs) > 1 and simulate_partial_leg_failure:
            # Safe recovery: cancel/flatten filled leg immediately so no naked short leg remains
            recovered = PaperOrder(
                order_id=f"PAPER-REC-{len(self.orders)+1}",
                proposal_id=proposal.proposal_id,
                symbol=proposal.symbol,
                asset_type=proposal.asset_type,
                side=proposal.side,
                quantity=0,
                fill_price=proposal.entry_price,
                stop_loss=proposal.stop_loss,
                target_price=proposal.target_price,
                status="RECOVERED_FLAT",
                timestamp=now_ist,
            )
            self.orders.append(recovered)
            return recovered

        order = PaperOrder(
            order_id=f"PAPER-{len(self.orders)+1}",
            proposal_id=proposal.proposal_id,
            symbol=proposal.symbol,
            asset_type=proposal.asset_type,
            side=proposal.side,
            quantity=approved_qty,
            fill_price=proposal.entry_price,
            stop_loss=proposal.stop_loss,
            target_price=proposal.target_price,
            status="FILLED",
            timestamp=now_ist,
        )
        self.orders.append(order)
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
