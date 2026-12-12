"""Central Supervisor / Monitoring Bot for StockYari V4.

Supervises all 4 independent strategy agents (Stock Scanner, Intraday, Swing, Options),
tracks per-agent health, errors, stale feeds, missed cycles, recovery, trade provenance,
open-position target/SL progress, and timestamped decision history.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.models.schemas import DataStatus, MarketDataRecord

IST = ZoneInfo("Asia/Kolkata")


@dataclass
class AgentTelemetry:
    agent_id: str
    agent_name: str
    strategy_scope: str
    status: str = "IDLE"
    enabled: bool = True
    cycles_run: int = 0
    missed_cycles: int = 0
    error_count: int = 0
    recovery_count: int = 0
    stale_data_events: int = 0
    signals_generated: int = 0
    last_run_at: Optional[str] = None
    last_error: Optional[str] = None
    execution_locked: bool = False


class CentralSupervisor:
    def __init__(self):
        self.agents: Dict[str, AgentTelemetry] = {
            "stock_scanner": AgentTelemetry("stock_scanner", "Stock Scanner Agent", "NSE Breakouts & Volume Surges"),
            "intraday": AgentTelemetry("intraday", "Intraday Agent", "ORB / VWAP Momentum (14:50 cutoff, 15:00 exit)"),
            "swing": AgentTelemetry("swing", "Swing Trading Agent", "Multi-Day Trend & Delivery Strength (₹3k risk / ₹6k-9k plan)"),
            "options": AgentTelemetry("options", "Options Agent", "Defined-Risk Vertical Spreads & Greeks", execution_locked=True),
        }
        self.decision_history: List[Dict[str, Any]] = []

    def _record_decision(self, agent_id: str, event: str, detail: Dict[str, Any], now_ist: Optional[datetime] = None) -> None:
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        self.decision_history.append({
            "timestamp": now.isoformat(),
            "agent_id": agent_id,
            "agent_name": self.agents[agent_id].agent_name if agent_id in self.agents else agent_id,
            "event": event,
            "detail": detail,
        })
        if len(self.decision_history) > 250:
            self.decision_history = self.decision_history[-250:]

    def record_cycle_success(self, agent_id: str, signals_count: int = 0, now_ist: Optional[datetime] = None) -> None:
        if agent_id not in self.agents:
            return
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        ag = self.agents[agent_id]
        if ag.status in ("ERROR", "DEGRADED"):
            ag.recovery_count += 1
            self._record_decision(agent_id, "AGENT_RECOVERED", {"previous_error": ag.last_error}, now)
        ag.cycles_run += 1
        ag.signals_generated += int(signals_count)
        ag.last_run_at = now.isoformat()
        ag.last_error = None
        ag.status = "LOCKED" if ag.execution_locked else "HEALTHY"
        self._record_decision(agent_id, "CYCLE_COMPLETED", {"signals": signals_count}, now)

    def record_agent_error(self, agent_id: str, error: str, now_ist: Optional[datetime] = None) -> None:
        if agent_id not in self.agents:
            return
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        ag = self.agents[agent_id]
        ag.error_count += 1
        ag.last_error = str(error)[:240]
        ag.status = "ERROR"
        self._record_decision(agent_id, "AGENT_ERROR", {"error": ag.last_error}, now)

    def record_missed_cycle(self, agent_id: str, reason: str, now_ist: Optional[datetime] = None) -> None:
        if agent_id not in self.agents:
            return
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        ag = self.agents[agent_id]
        ag.missed_cycles += 1
        ag.status = "DEGRADED"
        ag.last_error = reason
        self._record_decision(agent_id, "MISSED_CYCLE", {"reason": reason}, now)

    def record_stale_data(self, agent_id: str, symbol: str, data_status: str, now_ist: Optional[datetime] = None) -> None:
        if agent_id not in self.agents:
            return
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        ag = self.agents[agent_id]
        ag.stale_data_events += 1
        self._record_decision(agent_id, "STALE_DATA_BLOCKED", {"symbol": symbol, "data_status": data_status}, now)

    def set_options_execution_lock(self, locked: bool, detail: str = "", now_ist: Optional[datetime] = None) -> None:
        ag = self.agents["options"]
        ag.execution_locked = bool(locked)
        ag.status = "LOCKED" if locked else "HEALTHY"
        self._record_decision("options", "OPTIONS_SAFETY_GATE", {"locked": locked, "detail": detail}, now_ist)

    @staticmethod
    def _agent_id_for_trade(trade: Dict[str, Any]) -> str:
        atype = str(trade.get("asset_type") or "").upper()
        strat = str(trade.get("strategy_name") or "").upper()
        if atype == "OPTIONS" or "OPTION" in strat:
            return "options"
        if atype == "EQUITY_SWING" or "SWING" in strat:
            return "swing"
        if "SCAN" in strat:
            return "stock_scanner"
        return "intraday"

    def build_overview(
        self,
        all_trades: List[Dict[str, Any]],
        quotes: Dict[str, MarketDataRecord],
        portfolio_summary: Dict[str, Any],
        options_safety_report: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        per_agent_stats: Dict[str, Dict[str, Any]] = {
            aid: {
                **asdict(tel),
                "open_trades": 0,
                "closed_trades": 0,
                "wins": 0,
                "realized_pnl": 0.0,
                "unrealized_pnl": 0.0,
            }
            for aid, tel in self.agents.items()
        }

        tracked_open_trades: List[Dict[str, Any]] = []
        total_unrealized = 0.0

        for t in all_trades:
            aid = self._agent_id_for_trade(t)
            bucket = per_agent_stats[aid]
            status = str(t.get("status") or "").upper()
            if status == "OPEN":
                bucket["open_trades"] += 1
                sym = str(t.get("symbol") or "").upper()
                q = quotes.get(sym)
                entry = float(t.get("entry_price") or 0.0)
                sl = float(t.get("stop_loss") or 0.0)
                tgt = float(t.get("target_price") or 0.0)
                qty = int(t.get("quantity") or 0)
                cur_px = float(q.ltp) if (q and q.ltp > 0 and q.status in (DataStatus.LIVE, DataStatus.DELAYED)) else entry
                side = str(t.get("side") or "BUY").upper()
                upnl = ((cur_px - entry) if side == "BUY" else (entry - cur_px)) * qty
                bucket["unrealized_pnl"] = round(bucket["unrealized_pnl"] + upnl, 2)
                total_unrealized += upnl

                denom_tgt = abs(tgt - entry)
                denom_sl = abs(entry - sl)
                if side == "BUY":
                    tgt_prog = ((cur_px - entry) / denom_tgt * 100.0) if denom_tgt > 0 else 0.0
                    sl_prog = ((entry - cur_px) / denom_sl * 100.0) if denom_sl > 0 else 0.0
                else:
                    tgt_prog = ((entry - cur_px) / denom_tgt * 100.0) if denom_tgt > 0 else 0.0
                    sl_prog = ((cur_px - entry) / denom_sl * 100.0) if denom_sl > 0 else 0.0

                tracked_open_trades.append({
                    "order_id": t.get("order_id"),
                    "agent_id": aid,
                    "agent_name": per_agent_stats[aid]["agent_name"],
                    "symbol": sym,
                    "direction": side,
                    "strategy_name": t.get("strategy_name"),
                    "asset_type": t.get("asset_type"),
                    "entry_price": entry,
                    "current_price": round(cur_px, 2),
                    "stop_loss": sl,
                    "target_price": tgt,
                    "quantity": qty,
                    "capital_used": round(entry * qty, 2),
                    "risk_amount": float(t.get("allocated_risk") or 0.0),
                    "unrealized_pnl": round(upnl, 2),
                    "target_progress_pct": round(max(-100.0, min(100.0, tgt_prog)), 1),
                    "sl_risk_progress_pct": round(max(0.0, min(100.0, sl_prog)), 1),
                    "reasoning": t.get("reasoning"),
                    "opened_at": t.get("opened_at"),
                })
            else:
                bucket["closed_trades"] += 1
                npnl = float(t.get("net_pnl") or 0.0)
                bucket["realized_pnl"] = round(bucket["realized_pnl"] + npnl, 2)
                if npnl > 0:
                    bucket["wins"] += 1

        for aid, bucket in per_agent_stats.items():
            closed = bucket["closed_trades"]
            bucket["win_rate_pct"] = round((bucket["wins"] / closed) * 100.0, 1) if closed > 0 else 0.0

        return {
            "supervisor_status": "ACTIVE",
            "execution_mode": "PAPER_ONLY",
            "capital_label": "SIMULATED_PAPER_PORTFOLIO",
            "portfolio": {
                **portfolio_summary,
                "unrealized_pnl": round(total_unrealized, 2),
            },
            "agents": list(per_agent_stats.values()),
            "open_trades": tracked_open_trades,
            "options_safety": options_safety_report or {"all_passed": not self.agents["options"].execution_locked},
            "recent_decisions": list(reversed(self.decision_history[-50:])),
        }
