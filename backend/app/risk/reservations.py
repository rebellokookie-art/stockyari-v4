from typing import Dict

class RiskReservationLedger:
    """
    Tracks active planned risk reservations for Intraday+Options.
    - Total cumulative daily risk budget is Rs 3,000.
    - Profits NEVER replenish the Rs 3,000 daily risk budget.
    - Reservations are released only upon confirmed closure and reconciliation.
    """
    def __init__(self, daily_budget: float = 3000.0):
        self.daily_budget = daily_budget
        self.cumulative_consumed_budget: float = 0.0
        self.active_reservations: Dict[str, float] = {}

    @property
    def remaining_daily_budget(self) -> float:
        return max(0.0, self.daily_budget - self.cumulative_consumed_budget)

    def reserve(self, order_id: str, planned_risk: float) -> bool:
        if planned_risk <= 0 or planned_risk > self.remaining_daily_budget:
            return False
        self.active_reservations[order_id] = planned_risk
        self.cumulative_consumed_budget += planned_risk
        return True

    def confirm_close_and_reconcile(self, order_id: str, realized_pnl: float) -> float:
        """Releases active reservation on confirmed close; profits NEVER increase daily_budget."""
        released = self.active_reservations.pop(order_id, 0.0)
        # Note: cumulative_consumed_budget is NOT reduced by profits, so profits never replenish budget.
        return released
