import logging
import os
from dataclasses import dataclass, asdict
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.ai.research_agent import evaluate_setup_with_llm
from app.learning.self_improve import SelfLearningEngine

from app.config import RISK_POLICY
from app.models.schemas import (
    AssetType,
    DataStatus,
    MarketDataRecord,
    MarketRegime,
    RiskValidationResult,
    Side,
    TradeProposal,
)
from app.risk.engine import DeterministicRiskEngine
from app.execution.paper_gateway import PaperExecutionGateway
from app.portfolio.ledger_store import PersistentLedgerStore
from app.alerts.telegram import TelegramNotifier
from app.autonomy.agents import (
    MarketResearchAgent,
    StrategySelectionAgent,
    CapitalAllocationAgent,
    PortfolioManagementAndLearningAgent,
)

IST = ZoneInfo("Asia/Kolkata")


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
        self.control = AutonomyControlState()
        self._logger = logging.getLogger("stockyari.orchestrator")

    def recover_and_reconcile_on_restart(self) -> bool:
        """Recovers persisted open positions, realized losses, and control state after restart."""
        if not self.ledger.check_health():
            self.control.reconciled_after_restart = False
            return False

        open_trades = self.ledger.get_open_trades()
        all_trades = self.ledger.get_all_trades()

        self.risk.open_swing_risk = sum(
            t["allocated_risk"] for t in open_trades if t["asset_type"] == "EQUITY_SWING"
        )

        # Rehydrate seen proposal IDs so idempotency survives restarts
        for t in all_trades:
            self.gateway.seen_proposal_ids.add(t["proposal_id"])

        today_ist = datetime.now(IST).strftime("%Y-%m-%d")
        realized_today = sum(
            t["net_pnl"]
            for t in all_trades
            if t["status"] != "OPEN"
            and t["asset_type"] in ("EQUITY_INTRADAY", "OPTIONS")
            and (t.get("closed_at") or "").startswith(today_ist)
        )
        # Cumulative allocations for today remain consumed after a profitable close.
        # Open positions from an earlier session also retain their reservation until closed.
        self.risk.intraday_options_allocated_risk = sum(
            float(t["allocated_risk"])
            for t in all_trades
            if t["asset_type"] in ("EQUITY_INTRADAY", "OPTIONS")
            and (t["status"] == "OPEN" or (t.get("closed_at") or "").startswith(today_ist))
        )
        self.risk.update_intraday_options_mtm(realized_today, 0.0)

        saved_ctrl = self.ledger.load_state("autonomy_control")
        if isinstance(saved_ctrl, dict):
            for k, v in saved_ctrl.items():
                if hasattr(self.control, k) and k != "reconciled_after_restart":
                    setattr(self.control, k, v)

        self.control.reconciled_after_restart = True
        self.control.current_agent_state = "RECONCILED_READY"
        return True

    def check_fail_safes(self) -> Optional[str]:
        if self.control.emergency_pause or not self.control.master_autonomous_mode:
            return "Autonomy paused or disabled."
        if RISK_POLICY.EXECUTION_MODE != "PAPER_ONLY":
            return "Execution mode cannot be verified as PAPER_ONLY."
        if not self.control.provider_connected:
            return "Market data provider disconnected."
        if not self.ledger.check_health():
            return "Database unavailable."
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
    ) -> Dict[str, Any]:
        """Single authoritative path for both autonomous and manual paper trade execution."""
        # Options exit valuation currently lacks persisted leg-level marks. Fail closed rather
        # than opening a paper spread that would be monitored/closed against the underlying index.
        if proposal.asset_type == AssetType.OPTIONS:
            reason = "Options paper execution is disabled until leg-level mark-to-market and safe exit valuation are implemented."
            self.ledger.append_audit_log("OPTIONS_EXECUTION_BLOCKED", {"proposal_id": proposal.proposal_id, "symbol": proposal.symbol, "reason": reason})
            return {"approved": False, "reason": reason}

        val: RiskValidationResult = self.risk.validate_proposal(
            proposal, quote, now_ist, is_market_holiday=is_holiday
        )
        if not val.approved:
            self.ledger.append_audit_log("RISK_REJECTED", {"proposal_id": proposal.proposal_id, "symbol": proposal.symbol, "reason": val.reason})
            return {"approved": False, "reason": val.reason}

        order = self.gateway.execute_paper_order(proposal, val.approved_quantity, now_ist)
        if order.status != "FILLED" or order.quantity <= 0:
            self.ledger.append_audit_log("PAPER_RECOVERED_FLAT", {"order_id": order.order_id, "symbol": order.symbol, "status": order.status})
            return {"approved": False, "reason": f"Order recovered flat ({order.status}); no position opened."}

        agent_name = "Manual Paper Trade" if proposal.strategy_name == "MANUAL_PAPER" else "Strategy Agent"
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
            "target_price": order.target_price,
            "allocated_risk": val.allocated_risk,
            "status": "OPEN",
            "opened_at": now_ist.isoformat(),
            "reasoning": proposal.reasoning,
            "trailing_sl_enabled": True,
            "highest_price": order.fill_price,
            "lowest_price": order.fill_price,
            "data_status": quote.status.value,
            "data_provider": quote.source,
        }
        self.ledger.save_trade(trade_dict)
        self.ledger.append_audit_log("PAPER_FILL", {"order_id": order.order_id, "symbol": order.symbol, "qty": order.quantity, "risk": val.allocated_risk})
        self.control.last_execution_at = now_ist.isoformat()
        telegram_sent = self.notifier.send_trade_open(trade_dict)
        return {"approved": True, "order": trade_dict, "validation": asdict(val), "telegram_notified": telegram_sent}

    def close_trade_by_id(self, order_id: str, exit_price: float, reason: str = "MANUAL_EXIT", now_ist: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        trade = self.ledger.get_trade(order_id)
        if not trade or trade["status"] != "OPEN":
            return None
        pnl = self.portfolio_agent.compute_closed_trade_pnl(trade, exit_price)
        trade.update({
            "exit_price": float(exit_price),
            "gross_pnl": pnl["gross_pnl"],
            "charges": pnl["charges"],
            "net_pnl": pnl["net_pnl"],
            "status": reason,
            "closed_at": now.isoformat(),
        })
        self.ledger.save_trade(trade)
        if order_id in self.gateway.open_positions:
            self.gateway.open_positions[order_id].status = reason
            del self.gateway.open_positions[order_id]

        # A confirmed close ends exposure but does not refund the cumulative daily
        # risk allocation. Profits therefore never replenish today's ₹3,000 budget.
        if trade["asset_type"] in ("EQUITY_INTRADAY", "OPTIONS"):
            today_ist = now.strftime("%Y-%m-%d")
            realized_intraday = sum(
                t["net_pnl"]
                for t in self.ledger.get_all_trades()
                if t["status"] != "OPEN"
                and t["asset_type"] in ("EQUITY_INTRADAY", "OPTIONS")
                and (t.get("closed_at") or "").startswith(today_ist)
            )
            self.risk.update_intraday_options_mtm(realized_intraday, 0.0)
        else:
            self.risk.open_swing_risk = max(0.0, self.risk.open_swing_risk - float(trade["allocated_risk"]))

        self.ledger.append_audit_log("PAPER_CLOSE", {"order_id": order_id, "reason": reason, "net_pnl": pnl["net_pnl"]})
        self.notifier.send_trade_close(trade)
        return trade

    def force_square_off_intraday(self, quotes: Dict[str, MarketDataRecord], now_ist: Optional[datetime] = None) -> List[str]:
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        closed = []
        for t in self.ledger.get_open_trades():
            if t["asset_type"] in ("EQUITY_INTRADAY", "OPTIONS"):
                q = quotes.get(t["symbol"])
                if (
                    q
                    and q.ltp > 0
                    and q.status in (DataStatus.LIVE, DataStatus.DELAYED)
                    and q.delay_seconds <= RISK_POLICY.MAX_DATA_STALENESS_SECONDS
                ):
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
        self.control.last_scan_at = now_ist.isoformat()
        self.control.current_agent_state = "SCANNING"

        # 1. Monitor open positions & deterministic exits FIRST (independent of AI)
        exits_executed = self._monitor_open_positions(now_ist, quotes)

        # 2. Check fail-safes before allowing any new entries
        fail_reason = self.check_fail_safes()
        if fail_reason:
            self.control.current_agent_state = f"BLOCKED: {fail_reason}"
            return {"status": "BLOCKED", "reason": fail_reason, "exits": exits_executed, "new_orders": []}

        # 3. Market Research Agent
        regime, data_ok, data_msg = self.research_agent.evaluate_market(quotes, nifty_change_pct, vix)
        if not data_ok:
            self.control.current_agent_state = f"BLOCKED: {data_msg}"
            return {"status": "BLOCKED", "reason": data_msg, "exits": exits_executed, "new_orders": []}

        # 4. Strategy Selection Agent
        ranked = self.strategy_agent.scan_and_rank(
            candidates,
            regime,
            self.control.intraday_enabled,
            self.control.options_enabled,
            self.control.swing_enabled,
        )

        # 4b. AI Analysis / Learning Agent (when LLM API key is configured; fail-safe to deterministic rules)
        if ranked and self.control.learning_enabled and (os.getenv("GEMINI_API_KEY") or os.getenv("ANTHROPIC_API_KEY")):
            reviewed = []
            for cand in ranked:
                ai_eval = evaluate_setup_with_llm({
                    "symbol": cand.get("symbol"),
                    "strategy_name": cand.get("strategy_name"),
                    "asset_type": cand.get("asset_type").value if hasattr(cand.get("asset_type"), "value") else str(cand.get("asset_type")),
                    "entry_price": cand.get("entry_price"),
                    "stop_loss": cand.get("stop_loss"),
                    "target_price": cand.get("target_price"),
                    "market_regime": regime.value,
                })
                flags = ai_eval.get("risk_flags") or []
                if "LLM_ERROR_FAIL_SAFE" in flags:
                    reason = "Configured AI provider failed; blocking all new entries for this cycle."
                    self.ledger.append_audit_log("AI_PROVIDER_FAILURE_BLOCK", {"symbol": cand.get("symbol"), "reasoning": ai_eval.get("reasoning", "")})
                    self.control.current_agent_state = f"BLOCKED: {reason}"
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
            ranked, self.risk.remaining_intraday_options_risk, remaining_swing, regime
        )

        # 6. Deterministic Risk Validation + Autonomous Paper Execution
        executed_orders = []
        for prop in proposals:
            quote = quotes.get(prop.symbol)
            if not quote:
                continue
            res = self.execute_validated_proposal(prop, quote, now_ist, is_holiday=is_holiday)
            if res.get("approved"):
                executed_orders.append(res["order"]["order_id"])

        self.control.current_agent_state = "MONITORING"
        self.ledger.save_state("autonomy_control", asdict(self.control))
        return {
            "status": "OK",
            "regime": regime.value,
            "new_orders": executed_orders,
            "exits": exits_executed,
        }

    def _monitor_open_positions(self, now_ist: datetime, quotes: Dict[str, MarketDataRecord]) -> List[str]:
        if not self.ledger.check_health():
            return []
        exits = []
        open_trades = self.ledger.get_open_trades()
        unrealized_intraday = 0.0
        today_ist = now_ist.strftime("%Y-%m-%d")
        realized_intraday = sum(
            t["net_pnl"]
            for t in self.ledger.get_all_trades()
            if t["status"] != "OPEN"
            and t["asset_type"] in ("EQUITY_INTRADAY", "OPTIONS")
            and (t.get("closed_at") or "").startswith(today_ist)
        )

        for t in open_trades:
            q = quotes.get(t["symbol"])
            if (
                not q
                or q.ltp <= 0
                or q.status not in (DataStatus.LIVE, DataStatus.DELAYED)
                or q.delay_seconds > RISK_POLICY.MAX_DATA_STALENESS_SECONDS
            ):
                continue

            old_sl = float(t["stop_loss"])
            if self._apply_trailing_sl(t, q.ltp):
                self.ledger.save_trade(t)
                self.ledger.append_audit_log("TRAILING_SL_UPDATED", {"order_id": t["order_id"], "old_sl": old_sl, "new_sl": t["stop_loss"]})
                self.notifier.send_trailing_sl_update(t, old_sl, float(t["stop_loss"]))

            # Force 15:00 IST square-off for Intraday & Options; preserve Swing
            if now_ist.time() >= RISK_POLICY.INTRADAY_FORCE_SQUAREOFF and t["asset_type"] in ("EQUITY_INTRADAY", "OPTIONS"):
                exit_reason = "EOD_1500_SQUAREOFF"
            else:
                exit_reason = self.portfolio_agent.check_deterministic_exit(t, q.ltp)

            if exit_reason:
                closed_trade = self.close_trade_by_id(t["order_id"], q.ltp, reason=exit_reason, now_ist=now_ist)
                if closed_trade:
                    exits.append(f"{t['order_id']}:{exit_reason}")
                    if t["asset_type"] in ("EQUITY_INTRADAY", "OPTIONS"):
                        realized_intraday += closed_trade["net_pnl"]
            else:
                if t["asset_type"] in ("EQUITY_INTRADAY", "OPTIONS"):
                    mtm = (
                        (q.ltp - t["entry_price"]) * t["quantity"]
                        if t["side"] == "BUY"
                        else (t["entry_price"] - q.ltp) * t["quantity"]
                    )
                    unrealized_intraday += mtm

        alerts = self.risk.update_intraday_options_mtm(realized_intraday, unrealized_intraday)
        for a in alerts:
            if "RISK_WARNING_2400" in a:
                self.notifier.send_daily_risk_warning(self.risk.intraday_options_daily_loss, today_ist)
            elif "DAILY_LOSS_LOCK_3000" in a:
                self.notifier.send_daily_loss_lock(self.risk.intraday_options_daily_loss, today_ist)
            else:
                self.notifier.send_safe(a)
        return exits

    def get_portfolio_summary(self, quotes: Optional[Dict[str, MarketDataRecord]] = None) -> Dict[str, Any]:
        trades = self.ledger.get_all_trades() if self.ledger.check_health() else []
        open_trades = [t for t in trades if t["status"] == "OPEN"]
        closed_trades = [t for t in trades if t["status"] != "OPEN"]

        unrealized_pnl = 0.0
        for t in open_trades:
            q = quotes.get(t["symbol"]) if quotes else None
            ltp = q.ltp if (q and q.ltp > 0) else t["entry_price"]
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

        return {
            "execution_mode": RISK_POLICY.EXECUTION_MODE,
            "virtual_capital": RISK_POLICY.DEFAULT_VIRTUAL_CAPITAL,
            "current_equity": round(RISK_POLICY.DEFAULT_VIRTUAL_CAPITAL + realized_net + unrealized_pnl, 2),
            "realized_gross_pnl": round(realized_gross, 2),
            "total_charges": round(total_charges, 2),
            "realized_net_pnl": round(realized_net, 2),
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

    def get_control_center_status(self) -> Dict:
        return {
            **asdict(self.control),
            "daily_risk_consumed": round(self.risk.intraday_options_allocated_risk, 2),
            "remaining_daily_allocation": round(self.risk.remaining_intraday_options_risk, 2),
            "open_swing_risk": round(self.risk.open_swing_risk, 2),
            "daily_loss_locked": self.risk.daily_loss_locked,
            "daily_warning_triggered": self.risk.warning_2400_triggered,
            "active_positions_count": len(self.ledger.get_open_trades()) if self.ledger.check_health() else -1,
        }
