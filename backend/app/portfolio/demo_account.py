"""Persistent Demo Account & Per-Agent Virtual Capital Allocation for StockYari V5.

- Default virtual starting capital: ₹1,00,000 (configurable).
- Equal or custom per-agent allocations across the 10 independent AI trading agents.
- Strict isolation: an agent cannot spend another agent's allocated capital.
- Full balance reconciliation after every entry, partial exit, and full exit.
- Audited reset-demo-account with explicit confirmation.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.config import RISK_POLICY

IST = ZoneInfo("Asia/Kolkata")

TEN_AGENT_IDS: List[str] = [
    "technical_analysis",
    "options_intelligence",
    "order_flow",
    "institutional_intelligence",
    "macro_intelligence",
    "news_sentiment",
    "market_regime",
    "strategy_selection",
    "independent_risk_auditor",
    "trade_review",
]

DEFAULT_ALLOCATION_WEIGHTS: Dict[str, float] = {aid: 0.10 for aid in TEN_AGENT_IDS}


class DemoAccountService:
    """Manages persistent demo capital, per-agent allocations, and balance reconciliation."""

    CONFIG_KEY = "demo_account_config"
    HISTORY_KEY = "demo_account_reset_history"

    def __init__(self, ledger: Any):
        self.ledger = ledger

    def get_config(self) -> Dict[str, Any]:
        saved = self.ledger.load_state(self.CONFIG_KEY) if self.ledger.check_health() else None
        if isinstance(saved, dict) and float(saved.get("starting_capital", 0) or 0) > 0:
            allocs = saved.get("agent_allocations") or {}
            starting = float(saved["starting_capital"])
            normalized = self._normalize_allocations(starting, allocs)
            return {
                "starting_capital": round(starting, 2),
                "agent_allocations": normalized,
                "reset_count": int(saved.get("reset_count", 0) or 0),
                "last_reset_at": saved.get("last_reset_at"),
                "updated_at": saved.get("updated_at"),
            }
        starting = float(RISK_POLICY.DEFAULT_VIRTUAL_CAPITAL)
        cfg = {
            "starting_capital": round(starting, 2),
            "agent_allocations": self._normalize_allocations(starting, {}),
            "reset_count": 0,
            "last_reset_at": None,
            "updated_at": datetime.now(IST).isoformat(),
        }
        if self.ledger.check_health():
            self.ledger.save_state(self.CONFIG_KEY, cfg)
        return cfg

    @staticmethod
    def _normalize_allocations(starting_capital: float, raw: Dict[str, Any]) -> Dict[str, float]:
        if raw and all(aid in raw for aid in TEN_AGENT_IDS):
            parsed = {aid: round(max(0.0, float(raw[aid])), 2) for aid in TEN_AGENT_IDS}
            total = sum(parsed.values())
            if total > 0:
                if abs(total - starting_capital) > 1.0:
                    scale = starting_capital / total
                    parsed = {aid: round(v * scale, 2) for aid, v in parsed.items()}
                return parsed
        return {aid: round(starting_capital * DEFAULT_ALLOCATION_WEIGHTS[aid], 2) for aid in TEN_AGENT_IDS}

    def update_config(
        self,
        starting_capital: Optional[float] = None,
        agent_allocations: Optional[Dict[str, float]] = None,
    ) -> Dict[str, Any]:
        cfg = self.get_config()
        new_cap = float(starting_capital) if starting_capital is not None else float(cfg["starting_capital"])
        if new_cap < 1000.0:
            raise ValueError("Starting virtual capital must be at least ₹1,000.")
        allocs = self._normalize_allocations(new_cap, agent_allocations or cfg["agent_allocations"])
        if sum(allocs.values()) > new_cap + 1.0:
            raise ValueError("Sum of per-agent allocations cannot exceed starting virtual capital.")
        cfg["starting_capital"] = round(new_cap, 2)
        cfg["agent_allocations"] = allocs
        cfg["updated_at"] = datetime.now(IST).isoformat()
        self.ledger.save_state(self.CONFIG_KEY, cfg)
        self.ledger.append_audit_log("DEMO_ACCOUNT_CONFIG_UPDATED", {"starting_capital": cfg["starting_capital"]})
        return cfg

    @staticmethod
    def _trade_agent_id(trade: Dict[str, Any]) -> str:
        ctx = trade.get("trade_context") or {}
        if isinstance(ctx, dict) and ctx.get("agent_id"):
            return str(ctx["agent_id"])
        if trade.get("agent_id"):
            return str(trade["agent_id"])
        return "strategy_selection"

    def reconcile(self, quotes: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Reconcile demo account balances, exposure, realized/unrealized P&L, and per-agent wallets."""
        cfg = self.get_config()
        starting = float(cfg["starting_capital"])
        allocs = cfg["agent_allocations"]
        all_trades = self.ledger.get_all_trades() if self.ledger.check_health() else []

        # Only include active cycle trades (after last reset if reset_after_ts is set, or active ledger trades)
        total_realized = 0.0
        total_charges = 0.0
        total_open_exposure = 0.0
        total_unrealized = 0.0

        per_agent: Dict[str, Dict[str, Any]] = {}
        for aid in TEN_AGENT_IDS:
            alloc = float(allocs.get(aid, round(starting / len(TEN_AGENT_IDS), 2)))
            per_agent[aid] = {
                "agent_id": aid,
                "allocated_capital": round(alloc, 2),
                "open_exposure": 0.0,
                "realized_pnl": 0.0,
                "unrealized_pnl": 0.0,
                "charges": 0.0,
                "available_capital": round(alloc, 2),
                "equity": round(alloc, 2),
                "open_positions": 0,
                "closed_trades": 0,
                "wins": 0,
                "losses": 0,
                "win_rate": 0.0,
                "profit_factor": 0.0,
                "max_drawdown": 0.0,
                "max_drawdown_pct": 0.0,
            }

        closed_series: Dict[str, List[tuple[str, float]]] = {}
        for t in all_trades:
            aid = self._trade_agent_id(t)
            if aid not in per_agent:
                per_agent[aid] = {
                    "agent_id": aid,
                    "allocated_capital": 0.0,
                    "open_exposure": 0.0,
                    "realized_pnl": 0.0,
                    "unrealized_pnl": 0.0,
                    "charges": 0.0,
                    "available_capital": 0.0,
                    "equity": 0.0,
                    "open_positions": 0,
                    "closed_trades": 0,
                    "wins": 0,
                    "losses": 0,
                    "win_rate": 0.0,
                    "profit_factor": 0.0,
                    "max_drawdown": 0.0,
                    "max_drawdown_pct": 0.0,
                }
            wallet = per_agent[aid]
            charges = float(t.get("charges") or 0.0)
            net_pnl = float(t.get("net_pnl") or 0.0)
            total_charges += charges
            wallet["charges"] = round(wallet["charges"] + charges, 2)

            if t.get("status") == "OPEN":
                qty = int(t.get("quantity") or 0)
                entry = float(t.get("entry_price") or 0.0)
                exposure = round(entry * qty, 2)
                total_open_exposure += exposure
                wallet["open_exposure"] = round(wallet["open_exposure"] + exposure, 2)
                wallet["open_positions"] += 1
                # Include any partial-exit realized P&L already banked on this open trade
                if net_pnl != 0.0:
                    total_realized += net_pnl
                    wallet["realized_pnl"] = round(wallet["realized_pnl"] + net_pnl, 2)
                q = (quotes or {}).get(t["symbol"])
                if q is not None and getattr(q, "ltp", 0) > 0:
                    diff = (q.ltp - entry) if t["side"] == "BUY" else (entry - q.ltp)
                    unr = round(diff * qty, 2)
                    total_unrealized += unr
                    wallet["unrealized_pnl"] = round(wallet["unrealized_pnl"] + unr, 2)
            else:
                total_realized += net_pnl
                wallet["realized_pnl"] = round(wallet["realized_pnl"] + net_pnl, 2)
                wallet["closed_trades"] += 1
                if net_pnl > 0:
                    wallet["wins"] += 1
                else:
                    wallet.setdefault("losses", 0)
                    wallet["losses"] += 1
                ts_key = str(t.get("closed_at") or t.get("opened_at") or "")
                closed_series.setdefault(aid, []).append((ts_key, net_pnl))

        for aid, wallet in per_agent.items():
            wallet.setdefault("losses", 0)
            wallet.setdefault("profit_factor", 0.0)
            wallet.setdefault("max_drawdown", 0.0)
            wallet.setdefault("max_drawdown_pct", 0.0)
            series = sorted(closed_series.get(aid, []), key=lambda item: item[0])
            alloc_base = float(wallet["allocated_capital"] or 0.0)
            eq_curve = alloc_base
            peak = alloc_base
            max_dd = 0.0
            max_dd_pct = 0.0
            gross_win = 0.0
            gross_loss = 0.0
            for _, pnl_val in series:
                if pnl_val > 0:
                    gross_win += pnl_val
                else:
                    gross_loss += abs(pnl_val)
                eq_curve += pnl_val
                if eq_curve > peak:
                    peak = eq_curve
                dd = peak - eq_curve
                if dd > max_dd:
                    max_dd = dd
                    max_dd_pct = (dd / peak * 100.0) if peak > 0 else 0.0
            wallet["max_drawdown"] = round(max_dd, 2)
            wallet["max_drawdown_pct"] = round(max_dd_pct, 2)
            wallet["profit_factor"] = round(gross_win / gross_loss, 2) if gross_loss > 0 else (99.99 if gross_win > 0 else 0.0)
            wallet["equity"] = round(wallet["allocated_capital"] + wallet["realized_pnl"] + wallet["unrealized_pnl"], 2)
            wallet["available_capital"] = round(
                max(0.0, wallet["allocated_capital"] + wallet["realized_pnl"] - wallet["open_exposure"]), 2
            )
            c = wallet["closed_trades"]
            wallet["win_rate"] = round((wallet["wins"] / c) * 100.0, 1) if c > 0 else 0.0

        equity = round(starting + total_realized + total_unrealized, 2)
        available_cash = round(max(0.0, starting + total_realized - total_open_exposure), 2)

        return {
            "paper_only": RISK_POLICY.EXECUTION_MODE == "PAPER_ONLY",
            "starting_capital": round(starting, 2),
            "available_cash": available_cash,
            "open_exposure": round(total_open_exposure, 2),
            "realized_pnl": round(total_realized, 2),
            "unrealized_pnl": round(total_unrealized, 2),
            "total_charges": round(total_charges, 2),
            "equity": equity,
            "return_pct": round(((equity - starting) / starting) * 100.0, 2) if starting > 0 else 0.0,
            "reset_count": cfg["reset_count"],
            "last_reset_at": cfg["last_reset_at"],
            "agent_wallets": per_agent,
        }

    def buying_power(self, agent_id: Optional[str]) -> float:
        """Virtual cash one entry may use: an agent's own wallet, or the whole account for a manual trade."""
        snap = self.reconcile()
        cash = float(snap["available_cash"])
        if agent_id is None:
            return cash
        wallet = snap["agent_wallets"].get(agent_id) or {}
        return min(cash, float(wallet.get("available_capital") or 0.0))

    def can_agent_afford(self, agent_id: str, required_capital: float, quotes: Optional[Dict[str, Any]] = None) -> tuple[bool, float, str]:
        snap = self.reconcile(quotes=quotes)
        wallet = snap["agent_wallets"].get(agent_id)
        if not wallet:
            return False, 0.0, f"Unknown agent wallet: {agent_id}"
        avail = float(wallet["available_capital"])
        if required_capital > avail:
            return (
                False,
                avail,
                f"Agent {agent_id} capital isolated: needs ₹{required_capital:.2f}, available ₹{avail:.2f}.",
            )
        return True, avail, "OK"

    def reset_account(
        self,
        confirm: bool,
        starting_capital: Optional[float] = None,
        reason: str = "User requested demo account reset",
    ) -> Dict[str, Any]:
        if not confirm:
            raise ValueError("Explicit confirmation (confirm=true) is required to reset the demo account.")
        now_iso = datetime.now(IST).isoformat()
        prev_snap = self.reconcile()
        cfg = self.get_config()
        new_cap = float(starting_capital) if starting_capital is not None else float(cfg["starting_capital"])
        if new_cap < 1000.0:
            raise ValueError("Starting virtual capital must be at least ₹1,000.")

        # Clear ledger trades & daily risk locks cleanly inside persistent store
        cleared_trades = self.ledger.reset_demo_trades()
        new_cfg = {
            "starting_capital": round(new_cap, 2),
            "agent_allocations": self._normalize_allocations(new_cap, {}),
            "reset_count": int(cfg.get("reset_count", 0)) + 1,
            "last_reset_at": now_iso,
            "updated_at": now_iso,
        }
        self.ledger.save_state(self.CONFIG_KEY, new_cfg)

        history = self.ledger.load_state(self.HISTORY_KEY)
        entries = list(history.get("resets", [])) if isinstance(history, dict) else []
        entries.insert(
            0,
            {
                "reset_at": now_iso,
                "previous_equity": prev_snap["equity"],
                "previous_realized_pnl": prev_snap["realized_pnl"],
                "cleared_trades": cleared_trades,
                "new_starting_capital": new_cfg["starting_capital"],
                "reason": reason,
            },
        )
        self.ledger.save_state(self.HISTORY_KEY, {"resets": entries[:50]})
        self.ledger.append_audit_log(
            "DEMO_ACCOUNT_RESET",
            {
                "previous_equity": prev_snap["equity"],
                "cleared_trades": cleared_trades,
                "new_starting_capital": new_cfg["starting_capital"],
                "reason": reason,
            },
        )
        return self.reconcile()
