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


    def generate_periodic_report(self, trades: List[Dict], period: str = "weekly") -> Dict:
        """Produces daily, weekly, or monthly learning & weakness attribution reports."""
        closed = [t for t in trades if str(t.get("status") or "").upper() != "OPEN"]
        wins = [t for t in closed if float(t.get("net_pnl") or 0) > 0]
        losses = [t for t in closed if float(t.get("net_pnl") or 0) <= 0]
        weaknesses: Dict[str, int] = {}
        by_strategy: Dict[str, Dict[str, float]] = {}

        for t in closed:
            strat = str(t.get("strategy_name") or "UNKNOWN")
            bucket = by_strategy.setdefault(strat, {"trades": 0, "wins": 0, "net_pnl": 0.0})
            bucket["trades"] += 1
            npnl = float(t.get("net_pnl") or 0)
            bucket["net_pnl"] = round(bucket["net_pnl"] + npnl, 2)
            if npnl > 0:
                bucket["wins"] += 1
            tag = str(t.get("mistake_tag") or "").strip()
            if tag and tag != "NONE":
                weaknesses[tag] = weaknesses.get(tag, 0) + 1

        total_net = round(sum(float(t.get("net_pnl") or 0) for t in closed), 2)
        return {
            "period": period.upper(),
            "closed_trades": len(closed),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate_pct": round(len(wins) / len(closed) * 100.0, 2) if closed else 0.0,
            "total_net_pnl": total_net,
            "weakness_breakdown": weaknesses,
            "strategy_breakdown": by_strategy,
            "risk_limit_mutation_allowed": False,
            "auto_deploy_unvalidated_allowed": False,
        }
