from dataclasses import dataclass
from typing import Dict, List

@dataclass
class StrategyVersion:
    version: str
    params: Dict[str, float]
    approved_by_human: bool = False

class SelfLearningEngine:
    def __init__(self):
        self.active_version = StrategyVersion("v1.0", {"rvol_min": 2.0, "conviction_min": 75.0}, approved_by_human=True)
        self.history: List[StrategyVersion] = [self.active_version]

    def evaluate_promotion(self, candidate: StrategyVersion, oos_profit_factor: float, oos_trades: int, max_drawdown: float) -> bool:
        """Requires out-of-sample sample size, profit factor > 1.3, drawdown <= 3000, and human approval."""
        if oos_trades < 30 or oos_profit_factor < 1.3 or max_drawdown > 3000.0:
            return False
        if not candidate.approved_by_human:
            return False
        self.history.append(candidate)
        self.active_version = candidate
        return True

    def rollback(self) -> StrategyVersion:
        if len(self.history) > 1:
            self.history.pop()
            self.active_version = self.history[-1]
        return self.active_version
