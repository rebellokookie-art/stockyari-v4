import logging
import os
from dataclasses import dataclass, asdict
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.ai.research_agent import evaluate_setup_with_llm
from app.alerts.telegram import TelegramNotifier
from app.autonomy.agents import (
    CapitalAllocationAgent,
    MarketResearchAgent,
    PortfolioManagementAndLearningAgent,
    StrategySelectionAgent,
)
from app.autonomy.supervisor import CentralSupervisor
from app.config import RISK_POLICY
from app.execution.paper_gateway import PaperExecutionGateway
from app.learning.self_improve import SelfLearningEngine
from app.models.schemas import (
    AssetType,
    DataStatus,
    MarketDataRecord,
    MarketRegime,
    RiskValidationResult,
    Side,
    TradeProposal,
)
from app.portfolio.ledger_store import PersistentLedgerStore
from app.risk.engine import DeterministicRiskEngine
from app.strategies.options_engine import price_option_legs_from_chain

IST = ZoneInfo("Asia/Kolkata")


@dataclass
class AutonomyControlState:
    master_autonomous_mode: bool = True
    intraday_enabled: bool = True
    options_enabled: bool = True
    options_execution_verified: bool = False  # Gate remains disabled until leg-level safety is verified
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
    Central orchestrator coordinating all strategy agents + CentralSupervisor
    with strict Python fail-safes, trailing SL, leg-level options MTM,
    restart reconciliation, and PAPER_ONLY enforcement.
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
        self.supervisor = CentralSupervisor(ledger)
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
        if proposal.asset_type == AssetType.OPTIONS and not self.control.options_execution_verified:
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

        if proposal.agent_name:
            agent_name = proposal.agent_name
        elif proposal.strategy_name == "MANUAL_PAPER":
            agent_name = "Manual Paper Trade"
        elif proposal.asset_type == AssetType.EQUITY_SWING:
            agent_name = "Swing Trading Agent"
        elif proposal.asset_type == AssetType.OPTIONS:
            agent_name = "Options Agent"
        else:
            agent_name = "Intraday Agent"

        timeframe = proposal.timeframe or (
            "1D" if proposal.asset_type == AssetType.EQUITY_SWING
            else ("OPTIONS_CHAIN" if proposal.asset_type == AssetType.OPTIONS else "15m")
        )
        serialized_legs = [
            {
                "symbol": leg.symbol,
                "strike": leg.strike,
                "option_type": leg.option_type,
                "side": leg.side.value if hasattr(leg.side, "value") else str(leg.side),
                "premium": leg.premium,
                "lots": leg.lots,
                "lot_size": leg.lot_size,
            }
            for leg in (proposal.option_legs or [])
        ]
        capital_used = (
            float(val.allocated_risk)
            if proposal.asset_type == AssetType.OPTIONS
            else round(float(order.fill_price) * int(order.quantity), 2)
        )

        trade_dict = {
            "order_id": order.order_id,
            "proposal_id": order.proposal_id,
            "symbol": order.symbol,
            "asset_type": order.asset_type.value,
            "side": order.side.value,
            "strategy_name": proposal.strategy_name,
            "agent_name": agent_name,
            "timeframe": timeframe,
            "quantity": order.quantity,
            "entry_price": order.fill_price,
            "stop_loss": order.stop_loss,
            "original_stop_loss": order.stop_loss,
            "target_price": order.target_price,
            "allocated_risk": val.allocated_risk,
            "capital_used": capital_used,
            "option_legs": serialized_legs,
            "status": "OPEN",
            "opened_at": now_ist.isoformat(),
            "reasoning": proposal.reasoning,
            "exit_reasoning": "",
            "trailing_sl_enabled": True,
            "highest_price": order.fill_price,
            "lowest_price": order.fill_price,
            "data_status": quote.status.value,
            "data_provider": quote.source,
        }
        self.ledger.save_trade(trade_dict)
        self.ledger.append_audit_log("PAPER_FILL", {
            "order_id": order.order_id,
            "agent_name": agent_name,
            "symbol": order.symbol,
            "qty": order.quantity,
            "risk": val.allocated_risk,
            "capital_used": capital_used,
        })
        self.control.last_execution_at = now_ist.isoformat()
        telegram_sent = self.notifier.send_trade_open(trade_dict)
        return {"approved": True, "order": trade_dict, "validation": asdict(val), "telegram_notified": telegram_sent}

    def update_trade_levels(
        self,
        order_id: str,
        stop_loss: Optional[float] = None,
        target_price: Optional[float] = None,
        reason: str = "Trade levels updated",
    ) -> Dict[str, Any]:
        trade = self.ledger.get_trade(order_id)
        if not trade or trade["status"] != "OPEN":
            return {"ok": False, "error": "Open trade not found"}
        new_sl = float(stop_loss) if stop_loss is not None else float(trade["stop_loss"])
        new_tgt = float(target_price) if target_price is not None else float(trade["target_price"])
        if stop_loss is not None:
            ok, msg = self.portfolio_agent.validate_stop_adjustment(
                Side(trade["side"]),
                float(trade["entry_price"]),
                float(trade["stop_loss"]),
                new_sl,
            )
            if not ok:
                return {"ok": False, "error": msg}
        trade["stop_loss"] = new_sl
        trade["target_price"] = new_tgt
        self.ledger.save_trade(trade)
        self.ledger.append_audit_log("TRADE_LEVELS_UPDATED", {"order_id": order_id, "stop_loss": new_sl, "target_price": new_tgt, "reason": reason})
        self.notifier.send_trade_levels_updated(trade, float(trade["entry_price"]), new_sl, new_tgt, reason=reason)
        return {"ok": True, "trade": trade}

    def close_trade_by_id(
        self,
        order_id: str,
        exit_price: float,
        reason: str = "MANUAL_EXIT",
        now_ist: Optional[datetime] = None,
        override_gross_pnl: Optional[float] = None,
        exit_reasoning: str = "",
    ) -> Optional[Dict[str, Any]]:
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        trade = self.ledger.get_trade(order_id)
        if not trade or trade["status"] != "OPEN":
            return None
        if override_gross_pnl is not None:
            from app.portfolio.india_charges import calculate_indian_charges
            charges_info = calculate_indian_charges(
                trade["asset_type"],
                float(trade["entry_price"]) * max(1, int(trade["quantity"])),
                float(exit_price) * max(1, int(trade["quantity"])),
                orders_count=max(2, len(trade.get("option_legs") or []) * 2),
            )
            pnl = {
                "gross_pnl": round(override_gross_pnl, 2),
                "charges": round(charges_info["total_cost_with_slippage"], 2),
                "net_pnl": round(override_gross_pnl - charges_info["total_cost_with_slippage"], 2),
            }
        else:
            pnl = self.portfolio_agent.compute_closed_trade_pnl(trade, exit_price)
        trade.update({
            "exit_price": float(exit_price),
            "gross_pnl": pnl["gross_pnl"],
            "charges": pnl["charges"],
            "net_pnl": pnl["net_pnl"],
            "status": reason,
            "closed_at": now.isoformat(),
            "exit_reasoning": exit_reasoning or reason,
        })
        self.ledger.save_trade(trade)
        if order_id in self.gateway.open_positions:
            self.gateway.open_positions[order_id].status = reason
            del self.gateway.open_positions[order_id]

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

    def force_square_off_intraday(
        self,
        quotes: Dict[str, MarketDataRecord],
        now_ist: Optional[datetime] = None,
        option_chains: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> List[str]:
        now = (now_ist or datetime.now(IST)).astimezone(IST)
        closed = []
        for t in self.ledger.get_open_trades():
            if t["asset_type"] == "OPTIONS":
                oc = (option_chains or {}).get(t["symbol"])
                if oc and t.get("option_legs"):
                    ok, reason, _marks, mtm, net_val = price_option_legs_from_chain(t["option_legs"], oc)
                    if ok:
                        res = self.close_trade_by_id(
                            t["order_id"],
                            net_val,
                            reason="EOD_1500_SQUAREOFF",
                            now_ist=now,
                            override_gross_pnl=mtm,
                            exit_reasoning="15:00 IST square-off using live leg-level option chain marks",
                        )
                        if res:
                            closed.append(t["order_id"])
                        continue
                self._logger.error("15:00 IST options square-off blocked for %s (%s): no live leg marks.", t["symbol"], t["order_id"])
                self.ledger.append_audit_log("SQUAREOFF_BLOCKED_NO_QUOTE", {"order_id": t["order_id"], "symbol": t["symbol"]})
                continue

            if t["asset_type"] == "EQUITY_INTRADAY":
                q = quotes.get(t["symbol"])
                if (
                    q
                    and q.ltp > 0
                    and q.status in (DataStatus.LIVE, DataStatus.DELAYED)
                    and q.delay_seconds <= RISK_POLICY.MAX_DATA_STALENESS_SECONDS
                ):
                    res = self.close_trade_by_id(
                        t["order_id"],
                        q.ltp,
                        reason="EOD_1500_SQUAREOFF",
                        now_ist=now,
                        exit_reasoning="15:00 IST mandatory intraday square-off",
                    )
                    if res:
                        closed.append(t["order_id"])
                else:
                    self._logger.error("15:00 IST square-off blocked for %s (%s): no valid LIVE/DELAYED quote available.", t["symbol"], t["order_id"])
                    self.ledger.append_audit_log("SQUAREOFF_BLOCKED_NO_QUOTE", {"order_id": t["order_id"], "symbol": t["symbol"]})
                    self.notifier.send_safe(
                        f"STOCKYARI AI — SQUAREOFF DELAYED\n\nSymbol: {t['symbol']} ({t['order_id']})\nReason: No valid live quote available.",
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
        option_chains: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Dict:
        self.control.last_scan_at = now_ist.isoformat()
        self.control.current_agent_state = "SCANNING"

        # 1. Monitor open positions & deterministic exits FIRST (independent of AI)
        exits_executed = self._monitor_open_positions(now_ist, quotes, option_chains=option_chains)

        # 2. Check fail-safes before allowing any new entries
        fail_reason = self.check_fail_safes()
        if fail_reason:
            self.control.current_agent_state = f"BLOCKED: {fail_reason}"
            return {"status": "BLOCKED", "reason": fail_reason, "exits": exits_executed, "new_orders": []}

        # 3. Market Research Agent
        regime, data_ok, data_msg = self.research_agent.evaluate_market(quotes, nifty_change_pct, vix)
        if not data_ok:
            self.control.current_agent_state = f"BLOCKED: {data_msg}"
            for ag_name in ("Intraday Agent", "Swing Trading Agent", "Options Agent"):
                self.supervisor.record_stale_data(ag_name, data_msg, now_ist)
            return {"status": "BLOCKED", "reason": data_msg, "exits": exits_executed, "new_orders": []}

        # 4. Strategy Selection Agent
        ranked = self.strategy_agent.scan_and_rank(
            candidates,
            regime,
            self.control.intraday_enabled,
            self.control.options_enabled,
            self.control.swing_enabled,
        )

        # 4b. AI Analysis / Learning Agent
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
        opened_by_agent: Dict[str, int] = {}
        for prop in proposals:
            quote = quotes.get(prop.symbol)
            if not quote:
                continue
            res = self.execute_validated_proposal(prop, quote, now_ist, is_holiday=is_holiday)
            if res.get("approved"):
                executed_orders.append(res["order"]["order_id"])
                ag = res["order"].get("agent_name", "Strategy Agent")
                opened_by_agent[ag] = opened_by_agent.get(ag, 0) + 1

        if self.control.intraday_enabled:
            int_cands = sum(1 for c in candidates if c.get("asset_type") == AssetType.EQUITY_INTRADAY)
            self.supervisor.record_agent_run("Intraday Agent", now_ist, signals_count=int_cands, trades_opened=opened_by_agent.get("Intraday Agent", 0))
        if self.control.swing_enabled:
            sw_cands = sum(1 for c in candidates if c.get("asset_type") == AssetType.EQUITY_SWING)
            self.supervisor.record_agent_run("Swing Trading Agent", now_ist, signals_count=sw_cands, trades_opened=opened_by_agent.get("Swing Trading Agent", 0))
        if self.control.options_enabled:
            opt_cands = sum(1 for c in candidates if c.get("asset_type") == AssetType.OPTIONS)
            self.supervisor.record_agent_run("Options Agent", now_ist, signals_count=opt_cands, trades_opened=opened_by_agent.get("Options Agent", 0))

        self.control.current_agent_state = "MONITORING"
        self.ledger.save_state("autonomy_control", asdict(self.control))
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
        realized_intraday = sum(
            t["net_pnl"]
            for t in self.ledger.get_all_trades()
            if t["status"] != "OPEN"
            and t["asset_type"] in ("EQUITY_INTRADAY", "OPTIONS")
            and (t.get("closed_at") or "").startswith(today_ist)
        )

        for t in open_trades:
            if t["asset_type"] == "OPTIONS":
                oc = (option_chains or {}).get(t["symbol"])
                if not oc or not t.get("option_legs"):
                    continue
                ok, _msg, _marks, mtm, net_val = price_option_legs_from_chain(t["option_legs"], oc)
                if not ok:
                    continue
                if now_ist.time() >= RISK_POLICY.INTRADAY_FORCE_SQUAREOFF:
                    exit_reason = "EOD_1500_SQUAREOFF"
                else:
                    exit_reason = self.portfolio_agent.check_deterministic_exit(t, net_val)
                if exit_reason:
                    closed_trade = self.close_trade_by_id(
                        t["order_id"],
                        net_val,
                        reason=exit_reason,
                        now_ist=now_ist,
                        override_gross_pnl=mtm,
                        exit_reasoning=f"Options leg-level exit ({exit_reason}) at spread mark ₹{net_val}",
                    )
                    if closed_trade:
                        exits.append(f"{t['order_id']}:{exit_reason}")
                        realized_intraday += closed_trade["net_pnl"]
                else:
                    unrealized_intraday += mtm
                continue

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

            if now_ist.time() >= RISK_POLICY.INTRADAY_FORCE_SQUAREOFF and t["asset_type"] == "EQUITY_INTRADAY":
                exit_reason = "EOD_1500_SQUAREOFF"
            else:
                exit_reason = self.portfolio_agent.check_deterministic_exit(t, q.ltp)

            if exit_reason:
                closed_trade = self.close_trade_by_id(
                    t["order_id"],
                    q.ltp,
                    reason=exit_reason,
                    now_ist=now_ist,
                    exit_reasoning=f"{exit_reason} triggered at live LTP ₹{q.ltp}",
                )
                if closed_trade:
                    exits.append(f"{t['order_id']}:{exit_reason}")
                    if t["asset_type"] == "EQUITY_INTRADAY":
                        realized_intraday += closed_trade["net_pnl"]
            else:
                if t["asset_type"] == "EQUITY_INTRADAY":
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

    def get_portfolio_summary(
        self,
        quotes: Optional[Dict[str, MarketDataRecord]] = None,
        option_chains: Optional[Dict[str, Dict[str, Any]]] = None,
        balance_info: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        trades = self.ledger.get_all_trades() if self.ledger.check_health() else []
        open_trades = [t for t in trades if t["status"] == "OPEN"]
        closed_trades = [t for t in trades if t["status"] != "OPEN"]

        unrealized_pnl = 0.0
        capital_used = 0.0
        for t in open_trades:
            cap = float(t.get("capital_used") or (float(t["entry_price"]) * int(t["quantity"])))
            capital_used += cap
            if t["asset_type"] == "OPTIONS" and t.get("option_legs") and option_chains and t["symbol"] in option_chains:
                ok, _msg, _marks, mtm, _net_val = price_option_legs_from_chain(t["option_legs"], option_chains[t["symbol"]])
                if ok:
                    unrealized_pnl += mtm
                    continue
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

        is_simulated = True if not balance_info else bool(balance_info.get("is_simulated", True))
        base_capital = float(balance_info["available_capital"]) if (balance_info and not is_simulated) else RISK_POLICY.DEFAULT_VIRTUAL_CAPITAL
        current_equity = round(base_capital + realized_net + unrealized_pnl, 2)
        available_capital = round(max(0.0, current_equity - capital_used), 2)

        return {
            "execution_mode": RISK_POLICY.EXECUTION_MODE,
            "virtual_capital": RISK_POLICY.DEFAULT_VIRTUAL_CAPITAL,
            "capital_source": "SIMULATED" if is_simulated else str(balance_info.get("source", "BROKER_AUTHORIZED")),
            "is_simulated_capital": is_simulated,
            "available_capital": available_capital,
            "capital_used": round(capital_used, 2),
            "current_equity": current_equity,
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
            "supervisor_agents": {k: asdict(v) for k, v in self.supervisor.agents.items()},
        }
