import logging
import math
import threading
import time
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.ai.research_agent import build_transparent_trade_explanation, evaluate_setup_with_llm
from app.learning.self_improve import SelfLearningEngine

from app.config import NEWS_MAX_AGE_HOURS, RISK_POLICY
from app.models.schemas import (
    AssetType,
    DataStatus,
    MarketDataRecord,
    RiskValidationResult,
    Side,
    TradeProposal,
)
from app.risk.engine import DeterministicRiskEngine
from app.execution.paper_gateway import PaperExecutionGateway
from app.intelligence.market_intelligence import SECTOR_MAP
from app.portfolio.demo_account import DemoAccountService
from app.portfolio.ledger_store import PersistentLedgerStore, TradeConflict
from app.alerts.telegram import TelegramNotifier
from app.autonomy.specialist_agents import AgentInput, StockYariAIOrchestrator, TradeReviewAgent
from app.autonomy.agents import (
    MarketResearchAgent,
    StrategySelectionAgent,
    CapitalAllocationAgent,
    PortfolioManagementAndLearningAgent,
)

IST = ZoneInfo("Asia/Kolkata")

# The central wallet funds one or two trades, and all reviews must finish while prices are fresh.
MAX_AI_REVIEWS = 3

# Switches that belong to the operator. The API writes them; the worker only reads them.
OPERATOR_CONTROLS = (
    "master_autonomous_mode",
    "intraday_enabled",
    "options_enabled",
    "swing_enabled",
    "learning_enabled",
    "emergency_pause",
)


@dataclass
class AutonomyControlState:
    master_autonomous_mode: bool = True
    intraday_enabled: bool = True
    options_enabled: bool = True
    swing_enabled: bool = True
    learning_enabled: bool = True
    emergency_pause: bool = False
    current_agent_state: str = "IDLE"
    last_scan_at: Optional[str] = None
    last_execution_at: Optional[str] = None
    reconciled_after_restart: bool = True
    provider_connected: bool = True
    backend_consistent: bool = True
    instrument_master_valid: bool = True


class AutonomousOrchestrator:
    """
    Central orchestrator coordinating all 5 autonomous agents with strict
    Python fail-safes, trailing SL, restart reconciliation, and PAPER_ONLY enforcement.
    """

    def __init__(self, ledger: PersistentLedgerStore, notifier: Optional[TelegramNotifier] = None):
        self.ledger = ledger
        self.demo_account = DemoAccountService(ledger)
        self.notifier = notifier or TelegramNotifier(ledger=ledger)
        if self.notifier.ledger is None:
            self.notifier.ledger = ledger
        self.risk = DeterministicRiskEngine()
        self.gateway = PaperExecutionGateway()
        self.research_agent = MarketResearchAgent()
        self.strategy_agent = StrategySelectionAgent()
        self.allocation_agent = CapitalAllocationAgent()
        self.portfolio_agent = PortfolioManagementAndLearningAgent()
        self.learning_engine = SelfLearningEngine()
        self.specialist_orchestrator = StockYariAIOrchestrator()
        self.trade_reviewer = TradeReviewAgent()
        self.last_specialist_packets: Dict[str, Dict[str, Any]] = {}
        self.last_cycle_at: Optional[str] = None
        self.last_regime: str = "UNKNOWN"
        self.advance_decline_ratio: Optional[float] = None
        self.total_cycles_run: int = 0
        self._scan_cursor: int = 0
        self.control = AutonomyControlState()
        self._entry_lock = threading.RLock()
        self._risk_day = None
        self._logger = logging.getLogger("stockyari.orchestrator")

    def recover_and_reconcile_on_restart(self) -> bool:
        """Recovers persisted open positions, realized losses, and control state after restart."""
        if not self.ledger.check_health():
            self.control.reconciled_after_restart = False
            return False

        self._refresh_risk_day(datetime.now(IST), force=True)

        # Connection flags are not restored: they describe the feed before the restart, not after it.
        self._load_operator_controls()

        self.control.reconciled_after_restart = True
        self.control.current_agent_state = "RECONCILED_READY"
        return True

    def update_market_breadth(self, quotes: Dict[str, MarketDataRecord]) -> None:
        """Advance/decline ratio of a scan page; None when too few companies traded to judge."""
        changes = [
            q.change_pct
            for symbol, q in quotes.items()
            if symbol not in ("NIFTY", "BANKNIFTY", "INDIAVIX")
            and q.change_pct is not None
            and q.executable_at(symbol, q.received_timestamp, RISK_POLICY.MAX_DATA_STALENESS_SECONDS)
        ]
        advances = sum(change > 0 for change in changes)
        declines = sum(change < 0 for change in changes)
        enough = advances + declines >= 10
        self.advance_decline_ratio = round(advances / max(1, declines), 2) if enough else None

    def refresh_risk(self, now):
        with self._entry_lock:
            self._refresh_risk_day(now, force=True)

    def _refresh_risk_day(self, now, force=False):
        today_ist = now.strftime("%Y-%m-%d")
        if self._risk_day == today_ist and not force:
            return
        if self._risk_day and self._risk_day != today_ist:
            self.risk.daily_loss_locked = False
            self.risk.warning_2400_triggered = False
        open_trades = self.ledger.get_open_trades()
        all_trades = self.ledger.get_all_trades()

        self.risk.open_swing_risk = sum(
            t["allocated_risk"] for t in open_trades if t["asset_type"] == "EQUITY_SWING"
        )

        # Rehydrate seen proposal IDs so idempotency survives restarts
        for t in all_trades:
            self.gateway.seen_proposal_ids.add(t["proposal_id"])

        # Portfolio limits come from the ledger too, so they survive restarts and count both processes' trades.
        self.risk.open_positions_meta = {}
        for t in open_trades:
            sector = SECTOR_MAP.get(t["symbol"].upper(), "UNKNOWN")
            self.risk.register_open_position(t["symbol"], t["asset_type"], sector)
        # The loss streak is per session: only a win or the next trading day clears it.
        self.risk.consecutive_losses = 0
        closed_today = [
            t for t in all_trades if t["status"] != "OPEN" and (t.get("closed_at") or "").startswith(today_ist)
        ]
        for t in sorted(closed_today, key=lambda t: t["closed_at"]):
            self.risk.record_trade_outcome(t["net_pnl"])

        realized_today = self._realized_intraday_pnl(all_trades, today_ist)
        self.risk.intraday_options_allocated_risk = sum(
            float(t["allocated_risk"])
            for t in all_trades
            if t["asset_type"] in ("EQUITY_INTRADAY", "OPTIONS")
            and (t["status"] == "OPEN" or (t.get("closed_at") or "").startswith(today_ist))
        )
        unrealized = self.risk.intraday_options_unrealized_pnl if today_ist == self._risk_day else 0.0
        self.risk.update_intraday_options_mtm(realized_today, unrealized)
        if self.ledger.load_state(f"loss_lock:{today_ist}"):
            self.risk.daily_loss_locked = True
        self._risk_day = today_ist

    def _load_operator_controls(self) -> None:
        saved = self.ledger.load_state("autonomy_control") or {}
        for key in OPERATOR_CONTROLS:
            if key in saved:
                setattr(self.control, key, bool(saved[key]))

    def set_operator_controls(self, **updates: bool) -> None:
        self._load_operator_controls()
        for key, value in updates.items():
            setattr(self.control, key, value)
        self.ledger.save_state("autonomy_control", {key: getattr(self.control, key) for key in OPERATOR_CONTROLS})

    def _publish_runtime(self, state: str) -> None:
        """Share cycle progress with the API process, which has its own orchestrator that never runs cycles."""
        self.control.current_agent_state = state
        if not self.ledger.check_health():
            return
        self.ledger.save_state("autonomy_runtime", {
            "current_agent_state": state,
            "last_scan_at": self.control.last_scan_at,
            "last_execution_at": self.control.last_execution_at,
            "last_regime": self.last_regime,
            "total_cycles_run": self.total_cycles_run,
        })

    @staticmethod
    def _realized_intraday_pnl(trades: List[Dict[str, Any]], today_ist: str) -> float:
        """P&L booked today, including partial exits of positions that are still open."""
        return sum(
            float(t.get("net_pnl") or 0.0)
            for t in trades
            if t["asset_type"] in ("EQUITY_INTRADAY", "OPTIONS")
            and (t["status"] == "OPEN" or (t.get("closed_at") or "").startswith(today_ist))
        )

    def check_fail_safes(self) -> Optional[str]:
        if not self.ledger.check_health():
            return "Database unavailable."
        # Sync durable cross-process emergency stop & autonomy control state
        es_state = self.ledger.load_state("emergency_stop_state")
        if isinstance(es_state, dict):
            if es_state.get("active"):
                self.risk.trigger_emergency_stop(str(es_state.get("reason") or "Emergency stop active"))
            elif self.risk.emergency_stop_active:
                self.risk.clear_emergency_stop()
        self._load_operator_controls()

        if self.risk.emergency_stop_active:
            return f"Emergency stop active: {self.risk.emergency_stop_reason or 'User triggered'}"
        if self.control.emergency_pause or not self.control.master_autonomous_mode:
            return "Autonomy paused or disabled."
        if RISK_POLICY.EXECUTION_MODE != "PAPER_ONLY":
            return "Execution mode cannot be verified as PAPER_ONLY."
        if not self.control.provider_connected:
            return "Market data provider disconnected."
        if not self.control.instrument_master_valid:
            return "Instrument master invalid."
        if not self.control.reconciled_after_restart:
            return "Order reconciliation failed or pending."
        if not self.control.backend_consistent:
            return "Backend state inconsistent."
        if self.risk.daily_loss_locked:
            return "Daily Rs 3,000 loss lock active."
        return None

    @staticmethod
    def _apply_trailing_sl(trade: Dict[str, Any], ltp: float) -> bool:
        """Trails stop-loss favorably once trade reaches +1R profit. Returns True if SL moved."""
        if not trade.get("trailing_sl_enabled", True):
            return False
        entry = float(trade["entry_price"])
        orig_sl = float(trade.get("original_stop_loss", trade["stop_loss"]))
        curr_sl = float(trade["stop_loss"])
        initial_risk = abs(entry - orig_sl)
        if initial_risk <= 0:
            return False

        if trade["side"] == "BUY":
            if ltp >= entry + initial_risk:
                new_sl = round(max(entry, ltp - initial_risk * 0.75), 2)
                if new_sl > curr_sl:
                    trade["stop_loss"] = new_sl
                    trade["highest_price"] = max(float(trade.get("highest_price") or ltp), ltp)
                    return True
        else:
            if ltp <= entry - initial_risk:
                new_sl = round(min(entry, ltp + initial_risk * 0.75), 2)
                if new_sl < curr_sl:
                    trade["stop_loss"] = new_sl
                    trade["lowest_price"] = min(float(trade.get("lowest_price") or ltp), ltp)
                    return True
        return False

    def execute_validated_proposal(
        self,
        proposal: TradeProposal,
        quote: MarketDataRecord,
        now_ist: datetime,
        is_holiday: bool = False,
        manual: bool = False,
    ) -> Dict[str, Any]:
        """Single authoritative path for both autonomous and manual paper trade execution."""
        with self._entry_lock:
            self._refresh_risk_day(now_ist, force=True)
            return self._execute_entry(proposal, quote, now_ist, is_holiday, manual)

    def _switched_off(self, asset_type: AssetType) -> Optional[str]:
        """Why the operator's switches forbid an autonomous entry. Read from the ledger each time, so that
        they also stop a cycle that is already running, and apply to the ten agents as well."""
        self._load_operator_controls()
        if self.control.emergency_pause or not self.control.master_autonomous_mode:
            return "Autonomy paused or disabled."
        if asset_type == AssetType.EQUITY_INTRADAY and not self.control.intraday_enabled:
            return "Intraday trading is switched off."
        if asset_type == AssetType.EQUITY_SWING and not self.control.swing_enabled:
            return "Swing trading is switched off."
        return None

    def _execute_entry(self, proposal, quote, now_ist, is_holiday, manual):
        switched_off = None if manual else self._switched_off(proposal.asset_type)
        if switched_off:
            return {"approved": False, "reason": switched_off}
        if proposal.asset_type == AssetType.OPTIONS:
            from app.strategies.options_engine import evaluate_option_legs_mtm

            raw_oc = (proposal.trade_context or {}).get("option_chain") or {}
            oc_status = str(raw_oc.get("data_status") or "").upper()
            oc_rows = raw_oc.get("chain") if isinstance(raw_oc.get("chain"), list) else []
            mtm_check = (
                evaluate_option_legs_mtm(proposal.option_legs, oc_rows)
                if (oc_status in ("LIVE", "DELAYED") and oc_rows and proposal.option_legs)
                else {"valid": False}
            )
            if not mtm_check.get("valid"):
                reason = "Options paper execution is blocked until validated option_chain leg-level mark-to-market and safe exit valuation are supplied."
                self.ledger.append_audit_log("OPTIONS_EXECUTION_BLOCKED", {"proposal_id": proposal.proposal_id, "symbol": proposal.symbol, "reason": reason})
                return {"approved": False, "reason": reason}

        if proposal.proposal_id in self.gateway.seen_proposal_ids:
            return {"approved": False, "reason": "Duplicate proposal."}
        if not quote.executable_at(proposal.symbol, now_ist, RISK_POLICY.MAX_DATA_STALENESS_SECONDS):
            return {"approved": False, "reason": f"Invalid, stale or mismatched {quote.status.value} quote."}
        proposal.trade_context.setdefault("sector", SECTOR_MAP.get(proposal.symbol.upper(), "UNKNOWN"))
        val: RiskValidationResult = self.risk.validate_proposal(
            proposal, quote, now_ist, is_market_holiday=is_holiday
        )
        if not val.approved:
            self.ledger.append_audit_log("RISK_REJECTED", {"proposal_id": proposal.proposal_id, "symbol": proposal.symbol, "reason": val.reason})
            return {"approved": False, "reason": val.reason}

        bucket = "open_swing_risk" if proposal.asset_type == AssetType.EQUITY_SWING else "intraday_options_allocated_risk"
        # Risk sizing alone can ask for more shares than the virtual account can pay for.
        wallet_id = None if manual else self.demo_account._trade_agent_id({"trade_context": proposal.trade_context})
        buying_power = self.demo_account.buying_power(wallet_id)
        quantity = min(val.approved_quantity, int(buying_power // proposal.entry_price))
        if quantity <= 0:
            setattr(self.risk, bucket, max(0, getattr(self.risk, bucket) - val.allocated_risk))
            reason = f"Insufficient virtual capital: ₹{buying_power:,.2f} available, one share costs ₹{proposal.entry_price:,.2f}."
            self.ledger.append_audit_log("RISK_REJECTED", {"proposal_id": proposal.proposal_id, "symbol": proposal.symbol, "reason": reason})
            return {"approved": False, "reason": reason}

        has_depth = getattr(quote, "bid_qty", 0) > 0 or getattr(quote, "ask_qty", 0) > 0
        available = (quote.ask_qty if proposal.side == Side.BUY else quote.bid_qty) if has_depth else None
        order = self.gateway.execute_paper_order(proposal, quantity, now_ist, displayed_qty=available)
        filled_risk = abs(order.fill_price - order.stop_loss) * order.quantity
        if order.status not in ("FILLED", "PARTIAL_FILL") or order.quantity <= 0:
            setattr(self.risk, bucket, max(0, getattr(self.risk, bucket) - val.allocated_risk))
            self.ledger.append_audit_log("PAPER_RECOVERED_FLAT", {"order_id": order.order_id, "symbol": order.symbol, "status": order.status})
            return {"approved": False, "reason": f"Order recovered flat ({order.status}); no position opened."}

        setattr(self.risk, bucket, getattr(self.risk, bucket) - val.allocated_risk + filled_risk)
        val.allocated_risk = filled_risk
        ctx_agent_name = (proposal.trade_context or {}).get("agent_name")
        agent_name = "Manual Paper Trade" if proposal.strategy_name == "MANUAL_PAPER" else (ctx_agent_name or "Strategy Agent")
        risk_unit = max(0.01, abs(order.fill_price - order.stop_loss))
        target_1 = order.target_price
        target_2 = proposal.target_2
        if target_2 is None:
            target_2 = round(
                order.fill_price + 3.0 * risk_unit if order.side == Side.BUY else order.fill_price - 3.0 * risk_unit,
                2,
            )

        ctx = dict(proposal.trade_context or {})
        if proposal.option_legs:
            ctx["option_legs"] = [
                {
                    "symbol": leg.symbol,
                    "strike": leg.strike,
                    "option_type": leg.option_type,
                    "side": leg.side.value if hasattr(leg.side, "value") else str(leg.side),
                    "premium": leg.premium,
                    "lots": leg.lots,
                    "lot_size": leg.lot_size,
                }
                for leg in proposal.option_legs
            ]
        ctx["execution"] = {"status": order.status, "requested": order.requested_quantity,
                            "filled": order.quantity, "cancelled": order.requested_quantity - order.quantity}
        if "explanation" not in ctx:
            ctx["explanation"] = build_transparent_trade_explanation(
                {
                    "symbol": order.symbol,
                    "side": order.side.value,
                    "strategy_name": proposal.strategy_name,
                    "entry_price": order.fill_price,
                    "stop_loss": order.stop_loss,
                    "target_price": target_1,
                    "target_2": target_2,
                    "allocated_risk": filled_risk,
                    "market_regime": proposal.market_regime.value,
                    "reasoning": proposal.reasoning,
                    "indicators": ctx.get("indicators") or {},
                },
                intelligence=ctx.get("intelligence"),
                accepted=True,
                decision_reason=proposal.reasoning,
            )
        ctx.setdefault("market_regime", proposal.market_regime.value)
        ctx.setdefault("risk_reward_ratio", round(abs(target_1 - order.fill_price) / risk_unit, 2))
        ctx.setdefault("estimated_charges", round(val.estimated_charges, 2))
        ctx.setdefault("scan_timestamp", now_ist.isoformat())

        trade_dict = {
            "order_id": order.order_id,
            "proposal_id": order.proposal_id,
            "symbol": order.symbol,
            "asset_type": order.asset_type.value,
            "side": order.side.value,
            "strategy_name": proposal.strategy_name,
            "agent_name": agent_name,
            "quantity": order.quantity,
            "entry_price": order.fill_price,
            "stop_loss": order.stop_loss,
            "original_stop_loss": order.stop_loss,
            "target_price": target_1,
            "target_2": target_2,
            "allocated_risk": val.allocated_risk,
            "status": "OPEN",
            "opened_at": now_ist.isoformat(),
            "reasoning": proposal.reasoning,
            "trade_context": ctx,
            "trailing_sl_enabled": True,
            "highest_price": order.fill_price,
            "lowest_price": order.fill_price,
            "data_status": quote.status.value,
            "data_provider": quote.source,
        }
        try:
            self.ledger.save_trade(trade_dict, opening=True)
        except Exception as exc:
            setattr(self.risk, bucket, max(0, getattr(self.risk, bucket) - filled_risk))
            self.gateway.open_positions.pop(order.order_id, None)
            order.status = "REJECTED"
            if isinstance(exc, TradeConflict):
                return {"approved": False, "reason": str(exc)}
            raise
        self.ledger.append_audit_log("RISK_VALIDATED", {
            "order_id": order.order_id,
            "proposal_id": order.proposal_id,
            "symbol": order.symbol,
            "approved_qty": order.quantity,
            "allocated_risk": val.allocated_risk,
            "reason": val.reason,
        })
        self.ledger.append_audit_log("PAPER_FILL", {
            "order_id": order.order_id,
            "proposal_id": order.proposal_id,
            "symbol": order.symbol,
            "qty": order.quantity,
            "entry_price": order.fill_price,
            "risk": val.allocated_risk,
        })
        self.control.last_execution_at = now_ist.isoformat()
        telegram_sent = self.notifier.send_trade_open(trade_dict)
        return {"approved": True, "order": trade_dict, "validation": asdict(val), "telegram_notified": telegram_sent}

    def close_trade_by_id(self, order_id: str, exit_price: float, reason: str = "MANUAL_EXIT", now_ist: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        if not math.isfinite(exit_price) or exit_price <= 0 or reason.upper() == "OPEN":
            return None
        with self._entry_lock:
            trade = self.ledger.get_trade(order_id)
            if not trade or trade["status"] != "OPEN":
                return None
            expected_ver = trade.get("version")
            pnl = self.portfolio_agent.compute_closed_trade_pnl(trade, exit_price)
            prior_gross = float(trade.get("gross_pnl") or 0.0)
            prior_charges = float(trade.get("charges") or 0.0)
            prior_net = float(trade.get("net_pnl") or 0.0)
            trade.update({
                "exit_price": float(exit_price),
                "gross_pnl": round(prior_gross + pnl["gross_pnl"], 2),
                "charges": round(prior_charges + pnl["charges"], 2),
                "net_pnl": round(prior_net + pnl["net_pnl"], 2),
                "status": reason,
                "closed_at": now.isoformat(),
            })
            try:
                rev_rep = self.trade_reviewer.execute(AgentInput(symbol=trade["symbol"], closed_trade=trade, now_ist=now))
                ctx = dict(trade.get("trade_context") or {})
                ctx["post_trade_review"] = rev_rep.to_dict()
                trade["trade_context"] = ctx
                self.ledger.append_audit_log("TRADE_REVIEW_COMPLETED", {"order_id": order_id, "symbol": trade["symbol"], "findings": rev_rep.supporting_evidence})
            except Exception as exc:
                self._logger.warning("Post-trade review failed for %s: %s", order_id, exc)
            try:
                self.ledger.save_trade(trade, expected_version=expected_ver)
            except TradeConflict:
                return None
            if order_id in self.gateway.open_positions:
                self.gateway.open_positions[order_id].status = reason
                del self.gateway.open_positions[order_id]

            if trade["asset_type"] in ("EQUITY_INTRADAY", "OPTIONS"):
                today_ist = now.strftime("%Y-%m-%d")
                realized_intraday = self._realized_intraday_pnl(self.ledger.get_all_trades(), today_ist)
                self.risk.update_intraday_options_mtm(realized_intraday, 0.0)
                if self.risk.daily_loss_locked:
                    self.ledger.save_state(f"loss_lock:{today_ist}", {"locked": True})
            else:
                self.risk.open_swing_risk = max(0.0, self.risk.open_swing_risk - float(trade["allocated_risk"]))

            self.ledger.append_audit_log("PAPER_CLOSE", {"order_id": order_id, "symbol": trade["symbol"], "reason": reason, "exit_price": float(exit_price), "net_pnl": pnl["net_pnl"]})
            self.notifier.send_trade_close(trade)
            return trade

    def partial_close_trade_by_id(
        self,
        order_id: str,
        exit_qty: int,
        exit_price: float,
        reason: str = "PARTIAL_EXIT",
        now_ist: Optional[datetime] = None,
    ) -> Optional[Dict[str, Any]]:
        """Partially close an open paper trade, bank proportional P&L/charges, and scale remaining risk."""
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        if exit_qty <= 0 or not math.isfinite(exit_price) or exit_price <= 0:
            return None
        with self._entry_lock:
            trade = self.ledger.get_trade(order_id)
            if not trade or trade["status"] != "OPEN":
                return None
            expected_ver = trade.get("version")
            orig_qty = int(trade["quantity"])
            if exit_qty >= orig_qty:
                return self.close_trade_by_id(order_id, exit_price, reason=reason, now_ist=now)

            partial_leg = dict(trade, quantity=exit_qty)
            pnl = self.portfolio_agent.compute_closed_trade_pnl(partial_leg, exit_price)
            rem_qty = orig_qty - exit_qty
            risk_per_unit = float(trade["allocated_risk"]) / max(1, orig_qty)
            # A swing exit frees risk. The daily intraday budget is spent once: like a full exit, a partial one keeps it.
            swing = trade["asset_type"] == "EQUITY_SWING"
            released_risk = round(risk_per_unit * exit_qty, 2) if swing else 0.0
            new_alloc_risk = round(max(0.0, float(trade["allocated_risk"]) - released_risk), 2)

            ctx = dict(trade.get("trade_context") or {})
            partials = list(ctx.get("partial_exits") or [])
            partials.append({
                "ts": now.isoformat(),
                "qty": exit_qty,
                "exit_price": float(exit_price),
                "gross_pnl": pnl["gross_pnl"],
                "charges": pnl["charges"],
                "net_pnl": pnl["net_pnl"],
                "reason": reason,
            })
            ctx["partial_exits"] = partials

            trade.update({
                "quantity": rem_qty,
                "allocated_risk": new_alloc_risk,
                "gross_pnl": round(float(trade.get("gross_pnl") or 0.0) + pnl["gross_pnl"], 2),
                "charges": round(float(trade.get("charges") or 0.0) + pnl["charges"], 2),
                "net_pnl": round(float(trade.get("net_pnl") or 0.0) + pnl["net_pnl"], 2),
                "trade_context": ctx,
            })
            try:
                self.ledger.save_trade(trade, expected_version=expected_ver)
            except TradeConflict:
                return None

            if order_id in self.gateway.open_positions:
                self.gateway.open_positions[order_id].quantity = rem_qty

            if trade["asset_type"] in ("EQUITY_INTRADAY", "OPTIONS"):
                self._refresh_risk_day(now, force=True)
                if self.risk.daily_loss_locked:
                    self.ledger.save_state(f"loss_lock:{now.strftime('%Y-%m-%d')}", {"locked": True})
            else:
                self.risk.open_swing_risk = max(0.0, self.risk.open_swing_risk - released_risk)

            self.ledger.append_audit_log(
                "PAPER_PARTIAL_CLOSE",
                {
                    "order_id": order_id,
                    "symbol": trade["symbol"],
                    "exit_qty": exit_qty,
                    "remaining_qty": rem_qty,
                    "exit_price": float(exit_price),
                    "net_pnl": pnl["net_pnl"],
                },
            )
            self.notifier.send_partial_exit(
                trade=trade,
                exit_qty=exit_qty,
                exit_price=float(exit_price),
                remaining_qty=rem_qty,
                partial_pnl=pnl,
            )
            return trade

    def force_square_off_intraday(self, quotes: Dict[str, MarketDataRecord], now_ist: Optional[datetime] = None) -> List[str]:
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        closed = []
        for t in self.ledger.get_open_trades():
            if t["asset_type"] in ("EQUITY_INTRADAY", "OPTIONS"):
                q = quotes.get(t["symbol"])
                if q and q.executable_at(t["symbol"], now, RISK_POLICY.MAX_DATA_STALENESS_SECONDS):
                    res = self.close_trade_by_id(t["order_id"], q.ltp, reason="EOD_1500_SQUAREOFF", now_ist=now)
                    if res:
                        closed.append(t["order_id"])
                else:
                    self._logger.error("15:00 IST square-off blocked for %s (%s): no valid LIVE/DELAYED/CACHED quote available.", t["symbol"], t["order_id"])
                    self.ledger.append_audit_log("SQUAREOFF_BLOCKED_NO_QUOTE", {"order_id": t["order_id"], "symbol": t["symbol"]})
                    self.notifier.send_safe(
                        f"STOCKYARI AI — SQUAREOFF DELAYED\n\nSymbol: {t['symbol']} ({t['order_id']})\nReason: No valid live or cached quote available.",
                        dedup_key=f"SQ_NO_Q:{t['order_id']}:{now.strftime('%Y-%m-%d-%H')}",
                        event_type="SQUAREOFF_NO_QUOTE",
                        symbol=t["symbol"],
                    )
        return closed

    def run_cycle(
        self,
        now_ist: datetime,
        quotes: Dict[str, MarketDataRecord],
        candidates: List[Dict],
        nifty_change_pct: float = 0.5,
        vix: Optional[float] = None,
        is_holiday: bool = False,
    ) -> Dict:
        started = time.monotonic()
        self.control.last_scan_at = now_ist.isoformat()
        self._refresh_risk_day(now_ist)
        self.control.current_agent_state = "SCANNING"
        self.last_specialist_packets = {}

        # 1. Monitor open positions & deterministic exits FIRST (independent of AI)
        exits_executed = self._monitor_open_positions(now_ist, quotes)

        # 2. Check fail-safes before allowing any new entries
        fail_reason = self.check_fail_safes()
        if fail_reason:
            self._publish_runtime(f"BLOCKED: {fail_reason}")
            return {"status": "BLOCKED", "reason": fail_reason, "exits": exits_executed, "new_orders": []}

        # 3. Market Research Agent
        regime, data_ok, data_msg = self.research_agent.evaluate_market(quotes, nifty_change_pct, vix)
        if not data_ok:
            self._publish_runtime(f"BLOCKED: {data_msg}")
            return {"status": "BLOCKED", "reason": data_msg, "exits": exits_executed, "new_orders": []}

        # 4. Strategy Selection Agent
        ranked = self.strategy_agent.scan_and_rank(
            candidates,
            regime,
            self.control.intraday_enabled,
            self.control.options_enabled,
            self.control.swing_enabled,
        )

        # 4a. 10-Specialist-Agent Orchestrator (evidence aggregation & disagreement resolution)
        if ranked:
            fii_hist = self.ledger.get_fii_dii_history(days=1)
            fii_latest = fii_hist[0] if fii_hist else None
            specialist_passed: List[Dict] = []
            for cand in ranked:
                sym = str(cand.get("symbol") or "").upper()
                q_obj = quotes.get(sym)
                q_dict = {
                    "ltp": q_obj.ltp,
                    "bid": q_obj.bid,
                    "ask": q_obj.ask,
                    "bid_qty": q_obj.bid_qty,
                    "ask_qty": q_obj.ask_qty,
                    "depth_bids": q_obj.depth_bids,
                    "depth_asks": q_obj.depth_asks,
                    "source": q_obj.source,
                    "status": q_obj.status.value,
                } if q_obj else None
                ind_dict = dict(cand.get("indicators") or {})
                if q_obj and "ltp" not in ind_dict:
                    ind_dict["ltp"] = q_obj.ltp
                    ind_dict.setdefault("data_status", q_obj.status.value)
                news_items = self.ledger.get_market_news(symbol=sym, limit=8, max_age_hours=NEWS_MAX_AGE_HOURS)
                side_val = cand["side"].value if hasattr(cand["side"], "value") else str(cand["side"])
                atype_val = cand["asset_type"].value if hasattr(cand["asset_type"], "value") else str(cand["asset_type"])
                agent_inp = AgentInput(
                    symbol=sym,
                    quote=q_dict,
                    indicators=ind_dict,
                    option_chain=cand.get("option_chain"),
                    fii_dii=fii_latest,
                    news=news_items,
                    macro={
                        "india_vix": vix,
                        "nifty_change_pct": nifty_change_pct,
                        "advance_decline_ratio": cand.get("advance_decline_ratio", self.advance_decline_ratio),
                        "data_status": quotes["INDIAVIX"].status.value if vix and "INDIAVIX" in quotes else "UNAVAILABLE",
                    },
                    proposal={
                        "side": side_val,
                        "strategy_name": cand.get("strategy_name"),
                        "quality_score": cand.get("quality_score", 75.0),
                        "asset_type": atype_val,
                        "proposed_risk": cand.get("proposed_risk", 1500.0),
                    },
                    risk_state={
                        "daily_loss_locked": self.risk.daily_loss_locked,
                        "remaining_intraday_options_risk": self.risk.remaining_intraday_options_risk,
                    },
                    now_ist=now_ist,
                )
                packet = self.specialist_orchestrator.evaluate(agent_inp)
                self.last_specialist_packets[sym] = packet
                ctx = dict(cand.get("trade_context") or {})
                ctx["specialist_agents"] = {
                    "bullish_agents": packet["bullish_agents"],
                    "bearish_agents": packet["bearish_agents"],
                    "neutral_agents": packet["neutral_agents"],
                    "unavailable_agents": packet["unavailable_agents"],
                    "failed_agents": packet["failed_agents"],
                    "disagreement_detected": packet["disagreement_detected"],
                    "conflicts": packet["conflicts"],
                    "risk_auditor_approved": packet["risk_auditor_approved"],
                }
                cand["trade_context"] = ctx
                if not packet["risk_auditor_approved"]:
                    self.ledger.append_audit_log("SPECIALIST_RISK_AUDITOR_BLOCK", {"symbol": sym, "strategy": cand.get("strategy_name")})
                    continue
                if packet["disagreement_detected"]:
                    bull_n = len(packet["bullish_agents"])
                    bear_n = len(packet["bearish_agents"])
                    if (side_val == "BUY" and bear_n > bull_n) or (side_val == "SELL" and bull_n > bear_n):
                        self.ledger.append_audit_log("SPECIALIST_DISAGREEMENT_BLOCK", {"symbol": sym, "conflicts": packet["conflicts"]})
                        continue
                specialist_passed.append(cand)
            ranked = specialist_passed

        # 4b. AI Analysis / Learning Agent (when LLM API key is configured; fail-safe to deterministic rules)
        if ranked and self.control.learning_enabled and (os.getenv("GEMINI_API_KEY") or os.getenv("ANTHROPIC_API_KEY")):
            reviewed = []
            ranked = ranked[:MAX_AI_REVIEWS]
            with ThreadPoolExecutor(max_workers=len(ranked)) as pool:
                reviews = list(pool.map(evaluate_setup_with_llm, [{
                    "symbol": cand.get("symbol"),
                    "strategy_name": cand.get("strategy_name"),
                    "asset_type": (cand_asset.value if isinstance(cand_asset := cand.get("asset_type"), AssetType) else str(cand_asset)),
                    "entry_price": cand.get("entry_price"),
                    "stop_loss": cand.get("stop_loss"),
                    "target_price": cand.get("target_price"),
                    "market_regime": regime.value,
                } for cand in ranked]))
            for cand, ai_eval in zip(ranked, reviews, strict=False):
                flags = ai_eval.get("risk_flags") or []
                if "LLM_ERROR_FAIL_SAFE" in flags:
                    reason = "Configured AI provider failed; blocking all new entries for this cycle."
                    self.ledger.append_audit_log("AI_PROVIDER_FAILURE_BLOCK", {"symbol": cand.get("symbol"), "reasoning": ai_eval.get("reasoning", "")})
                    self._publish_runtime(f"BLOCKED: {reason}")
                    return {"status": "BLOCKED", "reason": reason, "exits": exits_executed, "new_orders": []}
                if ai_eval.get("decision") == "NO_TRADE":
                    self.ledger.append_audit_log("AI_VETO", {"symbol": cand.get("symbol"), "reasoning": ai_eval.get("reasoning", "")})
                    continue
                if ai_eval.get("reasoning"):
                    cand["reasoning"] = f"{cand.get('reasoning', '')} | AI: {ai_eval['reasoning'][:140]}"
                reviewed.append(cand)
            ranked = reviewed

        # 5. Capital Allocation Agent
        remaining_swing = max(0.0, self.risk.max_aggregate_swing_risk - self.risk.open_swing_risk)
        proposals = self.allocation_agent.allocate(
            [c for c in ranked if c["asset_type"] != AssetType.OPTIONS],
            self.risk.remaining_intraday_options_risk, remaining_swing, regime
        )

        # 6. Deterministic Risk Validation + Autonomous Paper Execution
        executed_orders = []
        affordable = self.demo_account.buying_power("strategy_selection")  # the wallet that owns central trades
        for prop in proposals:
            quote = quotes.get(prop.symbol)
            if not quote or prop.entry_price > affordable:
                continue
            # Steps such as an AI review take time, and the price must still be fresh now.
            placed_at = now_ist + timedelta(seconds=time.monotonic() - started)
            res = self.execute_validated_proposal(prop, quote, placed_at, is_holiday=is_holiday)
            if res.get("approved"):
                executed_orders.append(res["order"]["order_id"])

        self.last_cycle_at = now_ist.isoformat()
        self.last_regime = regime.value
        self.total_cycles_run += 1
        self._publish_runtime("MONITORING")
        try:
            dash = self.build_agents_dashboard(quotes=quotes, now_ist=now_ist)
            self.ledger.save_state("agents_dashboard_snapshot", dash)
        except Exception:
            pass
        return {
            "status": "OK",
            "regime": regime.value,
            "new_orders": executed_orders,
            "exits": exits_executed,
        }

    def _monitor_open_positions(
        self,
        now_ist: datetime,
        quotes: Dict[str, MarketDataRecord],
        option_chains: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> List[str]:
        if not self.ledger.check_health():
            return []
        exits = []
        open_trades = self.ledger.get_open_trades()
        unrealized_intraday = 0.0
        today_ist = now_ist.strftime("%Y-%m-%d")
        realized_intraday = self._realized_intraday_pnl(self.ledger.get_all_trades(), today_ist)

        for t in open_trades:
            if t["asset_type"] == "OPTIONS":
                oc_payload = (option_chains or {}).get(t["symbol"])
                if not oc_payload or str(oc_payload.get("data_status") or "").upper() not in ("LIVE", "DELAYED"):
                    continue
                raw_legs = (t.get("trade_context") or {}).get("option_legs") or []
                if not raw_legs:
                    continue
                from app.models.schemas import OptionLeg
                from app.strategies.options_engine import evaluate_option_legs_mtm

                legs = [
                    OptionLeg(
                        symbol=str(lg["symbol"]),
                        strike=float(lg["strike"]),
                        option_type=str(lg["option_type"]),
                        side=Side(lg["side"]),
                        premium=float(lg["premium"]),
                        lots=int(lg["lots"]),
                        lot_size=int(lg["lot_size"]),
                    )
                    for lg in raw_legs
                ]
                mtm_res = evaluate_option_legs_mtm(legs, oc_payload.get("chain") or [])
                if not mtm_res.get("valid"):
                    continue
                # Convert leg-level MTM back into per-unit spread mark consistent with entry_price
                per_unit_pnl = float(mtm_res["unrealized_pnl"]) / max(1, int(t["quantity"]))
                mark_px = round(
                    max(0.05, float(t["entry_price"]) + (per_unit_pnl if t["side"] == "BUY" else -per_unit_pnl)),
                    2,
                )
            else:
                q = quotes.get(t["symbol"])
                if not q or not q.executable_at(t["symbol"], now_ist, RISK_POLICY.MAX_DATA_STALENESS_SECONDS):
                    continue
                mark_px = q.ltp

            old_sl = float(t["stop_loss"])
            if self._apply_trailing_sl(t, mark_px):
                try:
                    self.ledger.save_trade(t, expected_version=t.get("version"))
                except TradeConflict:
                    continue
                self.ledger.append_audit_log("TRAILING_SL_UPDATED", {"order_id": t["order_id"], "old_sl": old_sl, "new_sl": t["stop_loss"]})
                self.notifier.send_trailing_sl_update(t, old_sl, float(t["stop_loss"]))

            exit_reason: Optional[str]
            if now_ist.time() >= RISK_POLICY.INTRADAY_FORCE_SQUAREOFF and t["asset_type"] in ("EQUITY_INTRADAY", "OPTIONS"):
                exit_reason = "EOD_1500_SQUAREOFF"
            else:
                exit_reason = self.portfolio_agent.check_deterministic_exit(t, mark_px)

            if exit_reason:
                closed_trade = self.close_trade_by_id(t["order_id"], mark_px, reason=exit_reason, now_ist=now_ist)
                if closed_trade:
                    exits.append(f"{t['order_id']}:{exit_reason}")
                    if t["asset_type"] in ("EQUITY_INTRADAY", "OPTIONS"):
                        realized_intraday += closed_trade["net_pnl"] - t["net_pnl"]
            else:
                if t["asset_type"] in ("EQUITY_INTRADAY", "OPTIONS"):
                    mtm = (
                        (mark_px - t["entry_price"]) * t["quantity"]
                        if t["side"] == "BUY"
                        else (t["entry_price"] - mark_px) * t["quantity"]
                    )
                    unrealized_intraday += mtm

        alerts = self.risk.update_intraday_options_mtm(realized_intraday, unrealized_intraday)
        if self.risk.daily_loss_locked:
            self.ledger.save_state(f"loss_lock:{today_ist}", {"locked": True})
        for a in alerts:
            if "RISK_WARNING_2400" in a:
                self.notifier.send_daily_risk_warning(self.risk.intraday_options_daily_loss, today_ist)
            elif "DAILY_LOSS_LOCK_3000" in a:
                self.notifier.send_daily_loss_lock(self.risk.intraday_options_daily_loss, today_ist)
            else:
                self.notifier.send_safe(a)
        return exits

    def get_trade_detail(self, order_id: str, current_quote: Optional[MarketDataRecord] = None) -> Optional[Dict[str, Any]]:
        """Builds full 17-field trade explanation + 7-stage visual timeline from persisted audit & trade data."""
        trade = self.ledger.get_trade(order_id)
        if not trade:
            return None

        entry = float(trade["entry_price"])
        sl = float(trade["stop_loss"])
        orig_sl = float(trade.get("original_stop_loss") or sl)
        tgt1 = float(trade["target_price"])
        risk_unit = abs(entry - orig_sl)
        tgt2 = trade.get("target_2")
        if tgt2 is None and risk_unit > 0:
            tgt2 = round(entry + 3.0 * risk_unit if trade["side"] == "BUY" else entry - 3.0 * risk_unit, 2)

        cur_px = (
            float(current_quote.ltp)
            if (current_quote and current_quote.ltp > 0)
            else (float(trade["exit_price"]) if trade.get("exit_price") is not None else entry)
        )
        qty = int(trade["quantity"])
        if trade["status"] == "OPEN":
            unrealized = round(((cur_px - entry) if trade["side"] == "BUY" else (entry - cur_px)) * qty, 2)
            realized = 0.0
        else:
            unrealized = 0.0
            realized = float(trade.get("net_pnl") or 0.0)

        rr_ratio = round(abs(tgt1 - entry) / risk_unit, 2) if risk_unit > 0 else 0.0
        ctx = trade.get("trade_context") or {}
        expl = ctx.get("explanation") or {}

        # Filter real audit logs for this order_id / proposal_id
        all_logs = self.ledger.get_audit_logs(300)
        matching_logs = [
            log_entry for log_entry in all_logs
            if (log_entry.get("details") or {}).get("order_id") == order_id
            or (log_entry.get("details") or {}).get("proposal_id") == trade.get("proposal_id")
        ]
        log_by_action: Dict[str, Dict[str, Any]] = {}
        trailing_events: List[Dict[str, Any]] = []
        for log_entry in matching_logs:
            act = str(log_entry.get("action") or "")
            log_by_action.setdefault(act, log_entry)
            if act == "TRAILING_SL_UPDATED":
                trailing_events.append(log_entry)

        is_closed = trade["status"] != "OPEN"
        timeline = [
            {
                "stage": "SCAN",
                "status": "COMPLETED",
                "timestamp": ctx.get("scan_timestamp") or trade["opened_at"],
                "detail": f"Detected {trade['strategy_name']} on {trade['symbol']} ({trade.get('data_status', 'LIVE')})",
            },
            {
                "stage": "ANALYSE",
                "status": "COMPLETED",
                "timestamp": ctx.get("scan_timestamp") or trade["opened_at"],
                "detail": expl.get("why_moving") or trade.get("reasoning") or "Technical & regime analysis recorded.",
            },
            {
                "stage": "APPROVE",
                "status": "COMPLETED",
                "timestamp": trade["opened_at"],
                "detail": f"Approved {trade['side']} {trade['symbol']} ({trade['asset_type']})",
            },
            {
                "stage": "RISK VALIDATION",
                "status": "COMPLETED",
                "timestamp": (log_by_action.get("RISK_VALIDATED") or {}).get("ts") or trade["opened_at"],
                "detail": (log_by_action.get("RISK_VALIDATED", {}).get("details") or {}).get("reason")
                or f"Allocated risk ₹{float(trade['allocated_risk']):.2f} within ₹3,000 limit.",
            },
            {
                "stage": "ENTRY",
                "status": "COMPLETED",
                "timestamp": trade["opened_at"],
                "detail": f"Paper fill Qty {qty} @ ₹{entry:.2f} (SL ₹{orig_sl:.2f}, T1 ₹{tgt1:.2f})",
            },
            {
                "stage": "MONITOR",
                "status": "COMPLETED" if is_closed else "ACTIVE",
                "timestamp": (trailing_events[-1].get("ts") if trailing_events else trade["opened_at"]),
                "detail": (
                    f"Trailing SL moved {len(trailing_events)}x (current SL ₹{sl:.2f})"
                    if trailing_events
                    else f"Monitoring SL ₹{sl:.2f} / T1 ₹{tgt1:.2f}"
                ),
            },
            {
                "stage": "EXIT",
                "status": "COMPLETED" if is_closed else "PENDING",
                "timestamp": trade.get("closed_at"),
                "detail": (
                    f"Closed ({trade['status']}) @ ₹{float(trade['exit_price']):.2f} | Net P&L ₹{realized:+.2f}"
                    if is_closed and trade.get("exit_price") is not None
                    else "Position still open."
                ),
            },
        ]

        return {
            "order_id": trade["order_id"],
            "proposal_id": trade["proposal_id"],
            "symbol": trade["symbol"],
            "asset_type": trade["asset_type"],
            "side": trade["side"],
            "strategy_name": trade["strategy_name"],
            "status": trade["status"],
            "entry_price": entry,
            "opened_at": trade["opened_at"],
            "current_price": round(cur_px, 2),
            "stop_loss": sl,
            "original_stop_loss": orig_sl,
            "target_1": tgt1,
            "target_2": tgt2,
            "risk_reward_ratio": rr_ratio,
            "position_size": qty,
            "allocated_risk": float(trade["allocated_risk"]),
            "unrealized_pnl": unrealized,
            "realized_pnl": realized,
            "gross_pnl": float(trade.get("gross_pnl") or 0.0),
            "charges": float(trade.get("charges") or 0.0),
            "data_status": trade.get("data_status") or "LIVE",
            "data_provider": trade.get("data_provider") or "",
            "market_conditions": expl.get("market_conditions") or {"regime": ctx.get("market_regime", "Not recorded for legacy trade")},
            "technical_indicators": expl.get("technical_indicators") or ctx.get("indicators") or {},
            "volume_and_order_flow": {
                "volume": expl.get("volume_confirmation") or "Not recorded for legacy trade",
                "order_flow": expl.get("order_flow_evidence") or "Not recorded for legacy trade",
            },
            "fii_dii_context": expl.get("fii_dii_context") or "Not recorded for legacy trade",
            "why_entered": expl.get("decision_reason") or trade.get("reasoning") or "Not recorded for legacy trade",
            "why_selected": expl.get("why_selected") or expl.get("why_moving") or trade.get("reasoning") or "Not recorded for legacy trade",
            "why_sl_and_targets": expl.get("sl_target_rationale") or f"SL ₹{orig_sl:.2f}, Target 1 ₹{tgt1:.2f} (1:{rr_ratio} R:R)",
            "risk_reward_and_check": expl.get("risk_reward_and_check") or {
                "risk_reward_ratio": rr_ratio,
                "allocated_risk": float(trade["allocated_risk"]),
                "within_2400_warning": float(trade["allocated_risk"]) <= 2400.0,
                "within_3000_cap": float(trade["allocated_risk"]) <= 3000.0,
                "summary": f"R:R 1:{rr_ratio} | Risk ₹{float(trade['allocated_risk']):.2f} within ₹2,400 warning / ₹3,000 daily & swing caps.",
            },
            "technical_evidence": expl.get("technical_evidence") or expl.get("technical_indicators") or ctx.get("indicators") or {},
            "volume_order_flow_evidence": expl.get("volume_order_flow_evidence") or {
                "volume_summary": expl.get("volume_confirmation") or "Not recorded",
                "order_flow_summary": expl.get("order_flow_evidence") or "Not recorded",
            },
            "confidence_score": expl.get("confidence_score") or ctx.get("confidence_score") or 75,
            "final_pnl": realized if is_closed else None,
            "invalidation_conditions": expl.get("invalidation_conditions") or [
                f"Price hits stop-loss ₹{sl:.2f}",
                "15:00 IST intraday square-off" if trade["asset_type"] == "EQUITY_INTRADAY" else "Trend structure invalidation",
            ],
            "timeline": timeline,
        }

    def get_portfolio_summary(
        self,
        quotes: Optional[Dict[str, MarketDataRecord]] = None,
        trades_snapshot: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        trades = trades_snapshot if trades_snapshot is not None else (self.ledger.get_all_trades() if self.ledger.check_health() else [])
        open_trades = [t for t in trades if t["status"] == "OPEN"]
        closed_trades = [t for t in trades if t["status"] != "OPEN"]

        unrealized_pnl = 0.0
        unpriced = []
        for t in open_trades:
            q = quotes.get(t["symbol"]) if quotes else None
            if not q or q.status not in (DataStatus.LIVE, DataStatus.DELAYED) or q.ltp <= 0 or q.delay_seconds > 15:
                unpriced.append(t["symbol"])
                continue
            ltp = q.ltp
            mtm = (ltp - t["entry_price"]) * t["quantity"] if t["side"] == "BUY" else (t["entry_price"] - ltp) * t["quantity"]
            unrealized_pnl += mtm

        realized_net = sum(t.get("net_pnl", 0.0) for t in closed_trades)
        realized_gross = sum(t.get("gross_pnl", 0.0) for t in closed_trades)
        total_charges = sum(t.get("charges", 0.0) for t in closed_trades)
        wins = [t for t in closed_trades if (t.get("net_pnl", 0.0) > 0)]
        losses = [t for t in closed_trades if (t.get("net_pnl", 0.0) <= 0)]
        win_rate = round((len(wins) / len(closed_trades)) * 100.0, 2) if closed_trades else 0.0
        gross_profit = sum(t.get("net_pnl", 0.0) for t in wins)
        gross_loss = abs(sum(t.get("net_pnl", 0.0) for t in losses))
        profit_factor = round(gross_profit / gross_loss, 2) if gross_loss > 0 else (round(gross_profit, 2) if gross_profit > 0 else 0.0)

        demo_cfg = self.demo_account.get_config() if self.ledger.check_health() else {"starting_capital": RISK_POLICY.DEFAULT_VIRTUAL_CAPITAL}
        base_cap = float(demo_cfg.get("starting_capital", RISK_POLICY.DEFAULT_VIRTUAL_CAPITAL))
        return {
            "execution_mode": RISK_POLICY.EXECUTION_MODE,
            "virtual_capital": base_cap,
            "current_equity": round(base_cap + realized_net + unrealized_pnl, 2),
            "realized_gross_pnl": round(realized_gross, 2),
            "total_charges": round(total_charges, 2),
            "realized_net_pnl": round(realized_net, 2),
            "unpriced_symbols": unpriced,
            "unrealized_pnl": round(unrealized_pnl, 2),
            "open_count": len(open_trades),
            "closed_count": len(closed_trades),
            "win_rate": win_rate,
            "profit_factor": profit_factor,
            "daily_risk_budget": RISK_POLICY.COMBINED_INTRADAY_OPTIONS_DAILY_RISK,
            "daily_risk_used": round(self.risk.intraday_options_allocated_risk, 2),
            "daily_risk_remaining": round(self.risk.remaining_intraday_options_risk, 2),
            "daily_warning_triggered": self.risk.warning_2400_triggered,
            "daily_loss_locked": self.risk.daily_loss_locked,
            "swing_open_risk": round(self.risk.open_swing_risk, 2),
            "swing_max_per_trade": RISK_POLICY.SWING_MAX_RISK_PER_TRADE,
        }

    def get_portfolio_analytics(
        self,
        quotes: Optional[Dict[str, MarketDataRecord]] = None,
        now_ist: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Computes comprehensive portfolio performance metrics, drawdown, equity curve, and segment/strategy breakdowns."""
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        trades = self.ledger.get_all_trades() if self.ledger.check_health() else []
        base = self.get_portfolio_summary(quotes, trades_snapshot=trades)
        closed_trades = [t for t in trades if t["status"] != "OPEN"]

        today_str = now.strftime("%Y-%m-%d")
        week_cutoff = (now - timedelta(days=7)).strftime("%Y-%m-%d")
        month_cutoff = (now - timedelta(days=30)).strftime("%Y-%m-%d")

        today_realized = 0.0
        weekly_realized = 0.0
        monthly_realized = 0.0

        wins: List[float] = []
        losses: List[float] = []
        strategy_map: Dict[str, Dict[str, Any]] = {}
        segment_map: Dict[str, Dict[str, Any]] = {
            "EQUITY_INTRADAY": {"segment": "Intraday", "trades": 0, "wins": 0, "net_pnl": 0.0},
            "EQUITY_SWING": {"segment": "Swing", "trades": 0, "wins": 0, "net_pnl": 0.0},
            "OPTIONS": {"segment": "Options", "trades": 0, "wins": 0, "net_pnl": 0.0},
        }

        # Sort closed trades chronologically for equity curve & max drawdown
        closed_sorted = sorted(closed_trades, key=lambda t: t.get("closed_at") or t.get("opened_at") or "")
        equity = float(base.get('virtual_capital') or RISK_POLICY.DEFAULT_VIRTUAL_CAPITAL)
        peak = equity
        max_dd = 0.0
        max_dd_pct = 0.0
        equity_curve = [{"ts": "Start", "equity": equity, "pnl": 0.0}]

        for t in closed_sorted:
            npnl = float(t.get("net_pnl") or 0.0)
            cdate = (t.get("closed_at") or "")[:10]
            if cdate == today_str:
                today_realized += npnl
            if cdate >= week_cutoff:
                weekly_realized += npnl
            if cdate >= month_cutoff:
                monthly_realized += npnl

            if npnl > 0:
                wins.append(npnl)
            else:
                losses.append(npnl)

            strat = str(t.get("strategy_name") or "UNKNOWN")
            sb = strategy_map.setdefault(strat, {"strategy": strat, "trades": 0, "wins": 0, "net_pnl": 0.0})
            sb["trades"] += 1
            if npnl > 0:
                sb["wins"] += 1
            sb["net_pnl"] = round(sb["net_pnl"] + npnl, 2)

            seg = str(t.get("asset_type") or "EQUITY_INTRADAY")
            seg_b = segment_map.setdefault(seg, {"segment": seg, "trades": 0, "wins": 0, "net_pnl": 0.0})
            seg_b["trades"] += 1
            if npnl > 0:
                seg_b["wins"] += 1
            seg_b["net_pnl"] = round(seg_b["net_pnl"] + npnl, 2)

            equity = round(equity + npnl, 2)
            if equity > peak:
                peak = equity
            dd = peak - equity
            if dd > max_dd:
                max_dd = dd
                max_dd_pct = (dd / peak) * 100.0 if peak > 0 else 0.0
            equity_curve.append({"ts": t.get("closed_at") or t.get("opened_at"), "equity": equity, "pnl": round(npnl, 2)})

        strategy_perf = []
        for sb in strategy_map.values():
            cnt = sb["trades"]
            strategy_perf.append({
                **sb,
                "win_rate": round((sb["wins"] / cnt) * 100.0, 1) if cnt > 0 else 0.0,
                "avg_pnl": round(sb["net_pnl"] / cnt, 2) if cnt > 0 else 0.0,
            })
        strategy_perf.sort(key=lambda x: x["net_pnl"], reverse=True)

        agent_map: Dict[str, Dict[str, Any]] = {}
        instrument_map: Dict[str, Dict[str, Any]] = {}
        for t in closed_sorted:
            npnl = float(t.get("net_pnl") or 0.0)
            ag_name = str(t.get("agent_name") or (t.get("trade_context") or {}).get("agent_name") or "Strategy Agent")
            ab = agent_map.setdefault(ag_name, {"agent": ag_name, "trades": 0, "wins": 0, "net_pnl": 0.0})
            ab["trades"] += 1
            if npnl > 0:
                ab["wins"] += 1
            ab["net_pnl"] = round(ab["net_pnl"] + npnl, 2)

            sym = str(t.get("symbol") or "UNKNOWN").upper()
            ib = instrument_map.setdefault(sym, {"symbol": sym, "trades": 0, "wins": 0, "net_pnl": 0.0})
            ib["trades"] += 1
            if npnl > 0:
                ib["wins"] += 1
            ib["net_pnl"] = round(ib["net_pnl"] + npnl, 2)

        agent_perf = [
            {**ab, "win_rate": round((ab["wins"] / ab["trades"]) * 100.0, 1) if ab["trades"] > 0 else 0.0}
            for ab in sorted(agent_map.values(), key=lambda x: x["net_pnl"], reverse=True)
        ]
        instrument_perf = [
            {**ib, "win_rate": round((ib["wins"] / ib["trades"]) * 100.0, 1) if ib["trades"] > 0 else 0.0}
            for ib in sorted(instrument_map.values(), key=lambda x: x["net_pnl"], reverse=True)
        ]

        segment_perf = []
        for seg_b in segment_map.values():
            cnt = seg_b["trades"]
            segment_perf.append({
                **seg_b,
                "win_rate": round((seg_b["wins"] / cnt) * 100.0, 1) if cnt > 0 else 0.0,
            })

        return {
            **base,
            "total_pnl": round(base["realized_net_pnl"] + base["unrealized_pnl"], 2),
            "todays_pnl": round(today_realized + base["unrealized_pnl"], 2),
            "weekly_pnl": round(weekly_realized + base["unrealized_pnl"], 2),
            "monthly_pnl": round(monthly_realized + base["unrealized_pnl"], 2),
            "avg_winning_trade": round(sum(wins) / len(wins), 2) if wins else 0.0,
            "avg_losing_trade": round(sum(losses) / len(losses), 2) if losses else 0.0,
            "max_drawdown": round(max_dd, 2),
            "max_drawdown_pct": round(max_dd_pct, 2),
            "strategy_performance": strategy_perf,
            "segment_performance": segment_perf,
            "agent_performance": agent_perf,
            "instrument_performance": instrument_perf,
            "equity_curve": equity_curve[-60:],
        }

    def get_control_center_status(self) -> Dict:
        runtime = (self.ledger.load_state("autonomy_runtime") or {}) if self.ledger.check_health() else {}
        return {
            **asdict(self.control),
            **{k: runtime[k] for k in ("current_agent_state", "last_scan_at", "last_execution_at") if k in runtime},
            "daily_risk_consumed": round(self.risk.intraday_options_allocated_risk, 2),
            "remaining_daily_allocation": round(self.risk.remaining_intraday_options_risk, 2),
            "open_swing_risk": round(self.risk.open_swing_risk, 2),
            "daily_loss_locked": self.risk.daily_loss_locked,
            "daily_warning_triggered": self.risk.warning_2400_triggered,
            "active_positions_count": len(self.ledger.get_open_trades()) if self.ledger.check_health() else -1,
        }

    def build_agents_dashboard(
        self,
        quotes: Optional[Dict[str, MarketDataRecord]] = None,
        now_ist: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Builds an independent per-agent dashboard for all 10 specialist agents."""
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        all_trades = self.ledger.get_all_trades() if self.ledger.check_health() else []
        logs = self.ledger.get_audit_logs(200) if self.ledger.check_health() else []

        # Rejection events from audit logs
        rejection_actions = {
            "RISK_REJECTED",
            "AI_VETO",
            "SPECIALIST_RISK_AUDITOR_BLOCK",
            "SPECIALIST_DISAGREEMENT_BLOCK",
            "OPTIONS_EXECUTION_BLOCKED",
            "AI_PROVIDER_FAILURE_BLOCK",
        }
        rejected_events = [
            {
                "ts": log_entry.get("ts"),
                "action": log_entry.get("action"),
                "symbol": (log_entry.get("details") or {}).get("symbol", ""),
                "reason": (log_entry.get("details") or {}).get("reason")
                or (log_entry.get("details") or {}).get("reasoning")
                or str((log_entry.get("details") or {}).get("conflicts") or log_entry.get("action")),
            }
            for log_entry in logs
            if log_entry.get("action") in rejection_actions
        ][:15]

        # Portfolio metrics shared / attributed by domain
        open_trades = [t for t in all_trades if t.get("status") == "OPEN"]
        closed_trades = [t for t in all_trades if t.get("status") != "OPEN"]
        total_unrealized = 0.0
        for t in open_trades:
            q = (quotes or {}).get(t["symbol"])
            if q and q.ltp > 0:
                diff = (q.ltp - float(t["entry_price"])) if t["side"] == "BUY" else (float(t["entry_price"]) - q.ltp)
                total_unrealized += diff * int(t["quantity"])
        total_unrealized = round(total_unrealized, 2)

        strategy_scopes = {
            "technical_analysis": "Multi-timeframe EMA/RSI/MACD/VWAP/ATR & price structure",
            "options_intelligence": "Option chain PCR, IV skew, OI buildup, Max Pain & Greeks",
            "order_flow": "Bid/Ask depth imbalance, spread & volume surge absorption",
            "institutional_intelligence": "FII/DII net cash/derivatives institutional flows",
            "macro_intelligence": "India VIX regime, global cues & rate/macro volatility",
            "news_sentiment": "Live NSE/corporate announcements & event risk",
            "market_regime": "TRENDING / RANGE_BOUND / HIGH_VOLATILITY regime classifier",
            "strategy_selection": "Strategy-to-regime fit & R:R gatekeeper",
            "independent_risk_auditor": "Immutable ₹3,000 intraday/options & ₹3,000 swing auditor",
            "trade_review": "7-dimension post-trade loss/mistake & expectancy reviewer",
        }

        from app.autonomy.independent_agents import AGENT_PROFILES

        demo_snap = self.demo_account.reconcile(quotes=quotes)
        wallets = demo_snap.get("agent_wallets", {})
        shared = (self.ledger.load_state("autonomy_runtime") or {}) if self.ledger.check_health() else {}
        cycles_run = self.total_cycles_run or int(shared.get("total_cycles_run") or 0)
        current_regime = shared.get("last_regime") or self.last_regime

        agents_out: List[Dict[str, Any]] = []
        for agent in self.specialist_orchestrator.agents:
            aid = agent.agent_id
            profile = AGENT_PROFILES.get(aid)
            runtime = self.ledger.load_state(f"agent_runtime:{aid}") if self.ledger.check_health() else None
            runtime = runtime if isinstance(runtime, dict) else {}
            wallet = wallets.get(aid, {})

            cb = getattr(agent, "breaker", None) or getattr(agent, "circuit_breaker", None)
            is_open = bool(cb and cb.is_open())
            failures = getattr(cb, "consecutive_failures", 0) if cb else 0

            # Collect latest signals for this agent (prefer independent runtime signals, fall back to specialist packets)
            signals: List[Dict[str, Any]] = list(runtime.get("signals") or [])
            if not signals:
                for sym, pkt in list(self.last_specialist_packets.items())[-10:]:
                    for rep in pkt.get("reports", []):
                        if rep.get("agent_id") == aid:
                            signals.append({
                                "symbol": sym,
                                "direction": rep.get("direction", "NEUTRAL"),
                                "confidence": rep.get("confidence", 0),
                                "status": rep.get("status", "UNKNOWN"),
                                "data_status": rep.get("data_status", "UNAVAILABLE"),
                                "evidence": (rep.get("supporting_evidence") or [])[:2],
                                "risk_notes": (rep.get("risk_observations") or [])[:2],
                            })

            # Per-agent isolated positions & trades
            dom_open = [t for t in open_trades if self.demo_account._trade_agent_id(t) == aid]
            dom_closed = [t for t in closed_trades if self.demo_account._trade_agent_id(t) == aid]
            dom_realized = float(wallet.get("realized_pnl") or 0.0)
            dom_unrealized = float(wallet.get("unrealized_pnl") or 0.0)
            dom_win_rate = float(wallet.get("win_rate") or 0.0)
            dom_risk_used = round(sum(float(t.get("allocated_risk") or 0.0) for t in dom_open), 2)

            decision_logs = list(runtime.get("decision_logs") or [])
            # Agent-specific rejections
            if aid == "independent_risk_auditor":
                agent_rejects = [r for r in rejected_events if "RISK" in r["action"] or "OPTIONS" in r["action"]][:5]
            else:
                agent_rejects = [
                    {"ts": d.get("ts"), "action": d.get("action"), "symbol": d.get("symbol", ""), "reason": d.get("reason", "")}
                    for d in decision_logs
                    if "REJECTED" in str(d.get("action", "")) or "BLOCKED" in str(d.get("action", "")) or "LOCKED" in str(d.get("action", ""))
                ][:5] or rejected_events[:2]

            err_logs = [
                {"ts": log_entry.get("ts"), "action": log_entry.get("action"), "detail": log_entry.get("details")}
                for log_entry in logs
                if "ERROR" in str(log_entry.get("action", "")) or "FAIL" in str(log_entry.get("action", ""))
            ][:5]

            agent_cycles = int(runtime.get("cycles_run") or 0) or cycles_run
            last_analysis = runtime.get("last_cycle_at") or self.last_cycle_at
            is_options_agent = aid == "options_intelligence"
            if self.control.emergency_pause or not self.control.master_autonomous_mode:
                status = "PAUSED"
            elif is_open:
                status = "DEGRADED"
            elif is_options_agent and (last_analysis or signals):
                status = "ANALYSIS_ONLY"
            elif last_analysis or signals:
                status = "ONLINE"
            else:
                status = "IDLE"

            active_sigs = [s for s in signals if str(s.get("direction", "")).upper() in ("BULLISH", "BEARISH")]
            last_rej_reason = agent_rejects[0]["reason"] if agent_rejects else (
                "Options paper execution locked pending leg-level MTM" if is_options_agent else ""
            )

            agents_out.append({
                "agent_id": aid,
                "agent_name": agent.agent_name,
                "enabled": not (self.control.emergency_pause or not self.control.master_autonomous_mode),
                "execution_mode": "ANALYSIS_ONLY" if is_options_agent else "AUTONOMOUS_PAPER",
                "strategy_scope": strategy_scopes.get(aid, "Autonomous specialist"),
                "watchlist": runtime.get("scan_symbols") or [],
                "status": status,
                "last_heartbeat": last_analysis or now.isoformat(),
                "last_analysis_at": last_analysis,
                "cycles_run": agent_cycles,
                "signals_generated": len(active_sigs),
                "trades_taken": len(dom_open) + len(dom_closed),
                "current_strategy": profile.strategy_scope if profile else strategy_scopes.get(aid, "Autonomous specialist"),
                "current_market_regime": runtime.get("last_regime") or current_regime,
                "allocated_capital": float(wallet.get("allocated_capital") or 0.0),
                "available_capital": float(wallet.get("available_capital") or 0.0),
                "open_exposure": float(wallet.get("open_exposure") or 0.0),
                "risk_used": dom_risk_used,
                "last_rejection_reason": last_rej_reason,
                "equity": float(wallet.get("equity") or 0.0),
                "latest_signals": signals[:5],
                "decision_logs": decision_logs[:8],
                "rejected_trades": agent_rejects,
                "active_positions_count": len(dom_open),
                "closed_trades": len(dom_closed),
                "wins": int(wallet.get("wins") or 0),
                "losses": int(wallet.get("losses") or 0),
                "realized_pnl": dom_realized,
                "unrealized_pnl": dom_unrealized,
                "win_rate": dom_win_rate,
                "profit_factor": float(wallet.get("profit_factor") or 0.0),
                "max_drawdown": float(wallet.get("max_drawdown") or 0.0),
                "max_drawdown_pct": float(wallet.get("max_drawdown_pct") or 0.0),
                "open_trades": [
                    {
                        "order_id": t["order_id"],
                        "symbol": t["symbol"],
                        "side": t["side"],
                        "quantity": t["quantity"],
                        "entry_price": t["entry_price"],
                        "stop_loss": t["stop_loss"],
                        "target_price": t["target_price"],
                        "allocated_risk": t.get("allocated_risk", 0.0),
                        "opened_at": t.get("opened_at"),
                    }
                    for t in dom_open[:10]
                ],
                "recent_closed_trades": [
                    {
                        "order_id": t["order_id"],
                        "symbol": t["symbol"],
                        "side": t["side"],
                        "quantity": t["quantity"],
                        "entry_price": t["entry_price"],
                        "exit_price": t.get("exit_price"),
                        "net_pnl": t.get("net_pnl", 0.0),
                        "status": t.get("status"),
                        "closed_at": t.get("closed_at"),
                    }
                    for t in dom_closed[-5:]
                ],
                "circuit_breaker_failures": failures,
                "error_logs": err_logs,
            })

        return {
            "generated_at": now.isoformat(),
            "paper_only": RISK_POLICY.EXECUTION_MODE == "PAPER_ONLY",
            "total_agents": len(agents_out),
            "online_agents": sum(1 for a in agents_out if a["status"] == "ONLINE"),
            "degraded_agents": sum(1 for a in agents_out if a["status"] == "DEGRADED"),
            "total_cycles_run": cycles_run,
            "current_regime": current_regime,
            "agents": agents_out,
        }
