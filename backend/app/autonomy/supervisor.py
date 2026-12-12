"""Central Supervisor & Monitoring Bot for StockYari V4.

Supervises all strategy agents (Stock Scanner Agent, Intraday Agent,
Swing Trading Agent, Options Agent) and maintains complete trade traceability,
live MTM/SL/Target progress, agent error/stale-data/missed-cycle tracking,
and recovery state.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.models.schemas import DataStatus, MarketDataRecord
from app.portfolio.ledger_store import PersistentLedgerStore
from app.strategies.options_engine import price_option_legs_from_chain

IST = ZoneInfo("Asia/Kolkata")

KNOWN_AGENTS = [
    "Stock Scanner Agent",
    "Intraday Agent",
    "Swing Trading Agent",
    "Options Agent",
]


@dataclass
class AgentHealthRecord:
    agent_name: str
    status: str = "IDLE"
    last_run_at: Optional[str] = None
    last_success_at: Optional[str] = None
    last_error: Optional[str] = None
    error_count: int = 0
    stale_data_count: int = 0
    missed_cycles: int = 0
    recovered_count: int = 0
    signals_generated: int = 0
    trades_opened: int = 0


class CentralSupervisor:
    """One central monitoring system supervising every strategy agent."""

    def __init__(self, ledger: PersistentLedgerStore):
        self.ledger = ledger
        self.agents: Dict[str, AgentHealthRecord] = {
            name: AgentHealthRecord(agent_name=name) for name in KNOWN_AGENTS
        }
        self._load_persisted_health()

    def _load_persisted_health(self) -> None:
        if not self.ledger.check_health():
            return
        saved = self.ledger.load_state("supervisor_agents_health")
        if isinstance(saved, dict):
            for name, payload in saved.items():
                if name in self.agents and isinstance(payload, dict):
                    for k, v in payload.items():
                        if hasattr(self.agents[name], k):
                            setattr(self.agents[name], k, v)

    def persist_health(self) -> None:
        if not self.ledger.check_health():
            return
        self.ledger.save_state(
            "supervisor_agents_health",
            {name: asdict(rec) for name, rec in self.agents.items()},
        )

    def record_agent_run(
        self,
        agent_name: str,
        now_ist: datetime,
        signals_count: int = 0,
        trades_opened: int = 0,
    ) -> None:
        rec = self.agents.setdefault(agent_name, AgentHealthRecord(agent_name=agent_name))
        was_degraded = rec.status in ("ERROR", "STALE_DATA", "MISSED_CYCLE")
        rec.status = "ACTIVE"
        rec.last_run_at = now_ist.isoformat()
        rec.last_success_at = now_ist.isoformat()
        rec.last_error = None
        rec.signals_generated += signals_count
        rec.trades_opened += trades_opened
        if was_degraded:
            rec.recovered_count += 1
            self.ledger.append_audit_log("AGENT_RECOVERED", {"agent_name": agent_name, "ts": now_ist.isoformat()})
        self.persist_health()

    def record_agent_error(self, agent_name: str, error: str, now_ist: datetime) -> None:
        rec = self.agents.setdefault(agent_name, AgentHealthRecord(agent_name=agent_name))
        rec.status = "ERROR"
        rec.last_run_at = now_ist.isoformat()
        rec.last_error = error[:300]
        rec.error_count += 1
        self.ledger.append_audit_log("AGENT_ERROR", {"agent_name": agent_name, "error": rec.last_error})
        self.persist_health()

    def record_stale_data(self, agent_name: str, reason: str, now_ist: datetime) -> None:
        rec = self.agents.setdefault(agent_name, AgentHealthRecord(agent_name=agent_name))
        rec.status = "STALE_DATA"
        rec.last_run_at = now_ist.isoformat()
        rec.last_error = reason[:300]
        rec.stale_data_count += 1
        self.ledger.append_audit_log("AGENT_STALE_DATA", {"agent_name": agent_name, "reason": rec.last_error})
        self.persist_health()

    def record_missed_cycle(self, agent_name: str, reason: str, now_ist: datetime) -> None:
        rec = self.agents.setdefault(agent_name, AgentHealthRecord(agent_name=agent_name))
        rec.status = "MISSED_CYCLE"
        rec.last_error = reason[:300]
        rec.missed_cycles += 1
        self.ledger.append_audit_log("AGENT_MISSED_CYCLE", {"agent_name": agent_name, "reason": rec.last_error})
        self.persist_health()

    @staticmethod
    def _compute_progress(entry: float, current: float, sl: float, tgt: float, side: str) -> Dict[str, float]:
        if entry <= 0 or current <= 0:
            return {"target_progress_pct": 0.0, "sl_distance_pct": 0.0}
        if side == "BUY":
            tgt_span = max(0.01, tgt - entry)
            sl_span = max(0.01, entry - sl)
            tgt_prog = ((current - entry) / tgt_span) * 100.0
            sl_dist = ((current - sl) / sl_span) * 100.0
        else:
            tgt_span = max(0.01, entry - tgt)
            sl_span = max(0.01, sl - entry)
            tgt_prog = ((entry - current) / tgt_span) * 100.0
            sl_dist = ((sl - current) / sl_span) * 100.0
        return {
            "target_progress_pct": round(max(-100.0, min(150.0, tgt_prog)), 2),
            "sl_distance_pct": round(max(-100.0, min(200.0, sl_dist)), 2),
        }

    def get_supervised_trades(
        self,
        quotes: Optional[Dict[str, MarketDataRecord]] = None,
        option_chains: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        if not self.ledger.check_health():
            return []
        trades = self.ledger.get_all_trades()
        enriched: List[Dict[str, Any]] = []
        for t in trades:
            entry = float(t["entry_price"])
            qty = int(t["quantity"])
            side = str(t["side"]).upper()
            sl = float(t["stop_loss"])
            tgt = float(t["target_price"])
            cap_used = float(t.get("capital_used") or round(entry * qty, 2))
            cur_px = entry
            unrealised = 0.0
            leg_marks: List[Dict[str, Any]] = []

            if t["status"] == "OPEN":
                if t["asset_type"] == "OPTIONS" and t.get("option_legs") and option_chains and t["symbol"] in option_chains:
                    ok, _msg, marks, mtm, net_val = price_option_legs_from_chain(t["option_legs"], option_chains[t["symbol"]])
                    if ok:
                        cur_px = net_val
                        unrealised = mtm
                        leg_marks = marks
                elif quotes and t["symbol"] in quotes and quotes[t["symbol"]].ltp > 0:
                    cur_px = quotes[t["symbol"]].ltp
                    unrealised = round(
                        (cur_px - entry) * qty if side == "BUY" else (entry - cur_px) * qty,
                        2,
                    )
            else:
                cur_px = float(t.get("exit_price") or entry)

            prog = self._compute_progress(entry, cur_px, sl, tgt, side)
            enriched.append({
                "order_id": t["order_id"],
                "proposal_id": t["proposal_id"],
                "agent_name": t.get("agent_name") or "Strategy Agent",
                "strategy_name": t["strategy_name"],
                "timeframe": t.get("timeframe") or ("1D" if t["asset_type"] == "EQUITY_SWING" else "15m"),
                "symbol": t["symbol"],
                "direction": side,
                "asset_type": t["asset_type"],
                "entry_price": entry,
                "current_price": cur_px,
                "stop_loss": sl,
                "target_price": tgt,
                "quantity": qty,
                "capital_used": cap_used,
                "risk_amount": float(t["allocated_risk"]),
                "status": t["status"],
                "unrealised_pnl": unrealised if t["status"] == "OPEN" else 0.0,
                "realised_pnl": float(t.get("net_pnl") or 0.0) if t["status"] != "OPEN" else 0.0,
                "target_progress_pct": prog["target_progress_pct"],
                "sl_distance_pct": prog["sl_distance_pct"],
                "reasoning": t.get("reasoning", ""),
                "exit_reasoning": t.get("exit_reasoning", ""),
                "opened_at": t["opened_at"],
                "closed_at": t.get("closed_at"),
                "leg_marks": leg_marks,
            })
        return enriched

    def get_snapshot(
        self,
        quotes: Optional[Dict[str, MarketDataRecord]] = None,
        option_chains: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        supervised_trades = self.get_supervised_trades(quotes=quotes, option_chains=option_chains)
        open_trades = [t for t in supervised_trades if t["status"] == "OPEN"]
        closed_trades = [t for t in supervised_trades if t["status"] != "OPEN"]
        by_agent: Dict[str, Dict[str, Any]] = {}
        for name, rec in self.agents.items():
            agent_trades = [t for t in supervised_trades if t["agent_name"] == name]
            by_agent[name] = {
                **asdict(rec),
                "open_trades": sum(1 for t in agent_trades if t["status"] == "OPEN"),
                "closed_trades": sum(1 for t in agent_trades if t["status"] != "OPEN"),
                "realised_pnl": round(sum(t["realised_pnl"] for t in agent_trades), 2),
                "unrealised_pnl": round(sum(t["unrealised_pnl"] for t in agent_trades), 2),
            }
        return {
            "agents": by_agent,
            "open_trades": open_trades,
            "closed_trades_count": len(closed_trades),
            "total_capital_used": round(sum(t["capital_used"] for t in open_trades), 2),
            "total_unrealised_pnl": round(sum(t["unrealised_pnl"] for t in open_trades), 2),
            "total_realised_pnl": round(sum(t["realised_pnl"] for t in closed_trades), 2),
        }
