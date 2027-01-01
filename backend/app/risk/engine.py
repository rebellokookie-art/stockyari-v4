import math
from datetime import datetime, time
from typing import Dict, List, Optional
from app.config import RISK_POLICY
from app.models.schemas import (
    AssetType, DataStatus, MarketDataRecord, OptionLeg, RiskValidationResult, Side, TradeProposal
)
from app.portfolio.india_charges import calculate_indian_charges

class DeterministicRiskEngine:
    """
    Absolute Python Risk Authority for MY STOCK YAARI AI.
    - Shared Rs 3,000 daily risk budget for Intraday + Options.
    - Separate Rs 3,000 per-trade risk bucket for Swing (1:2 to 1:3 RR).
    - Tracks realized+unrealized MTM loss separately from remaining risk budget.
    - Hard daily loss lock at Rs 3,000 (warning at Rs 2,400); never resets same day.
    """

    def __init__(self, max_aggregate_swing_risk: float = RISK_POLICY.DEFAULT_MAX_AGGREGATE_SWING_RISK):
        self.policy = RISK_POLICY
        self.max_aggregate_swing_risk = max_aggregate_swing_risk

        # Intraday + Options shared daily bucket
        self.intraday_options_allocated_risk: float = 0.0
        self.intraday_options_realized_pnl: float = 0.0
        self.intraday_options_unrealized_pnl: float = 0.0
        self.daily_loss_locked: bool = False
        self.warning_2400_triggered: bool = False

        # Swing separate bucket
        self.open_swing_risk: float = 0.0
        self.swing_realized_pnl: float = 0.0
        self.swing_unrealized_pnl: float = 0.0

        # Additional deterministic protections (V4.4-V4.6)
        self.max_concurrent_intraday: int = 5
        self.max_concurrent_swing: int = 3
        self.max_same_sector_positions: int = 2
        self.max_consecutive_losses: int = 3
        self.consecutive_losses: int = 0
        self.emergency_stop_active: bool = False
        self.emergency_stop_reason: str = ""
        self.open_positions_meta: Dict[str, Dict[str, str]] = {}  # symbol -> {bucket, sector}
        self.seen_proposal_ids: set = set()

    @property
    def intraday_options_net_pnl(self) -> float:
        return self.intraday_options_realized_pnl + self.intraday_options_unrealized_pnl

    @property
    def intraday_options_daily_loss(self) -> float:
        return max(0.0, -self.intraday_options_net_pnl)

    @property
    def remaining_intraday_options_risk(self) -> float:
        return max(0.0, self.policy.COMBINED_INTRADAY_OPTIONS_DAILY_RISK - self.intraday_options_allocated_risk)

    def update_intraday_options_mtm(self, realized_pnl: float, unrealized_pnl: float) -> List[str]:
        self.intraday_options_realized_pnl = realized_pnl
        self.intraday_options_unrealized_pnl = unrealized_pnl
        alerts: List[str] = []

        loss = self.intraday_options_daily_loss
        if loss >= self.policy.DAILY_LOSS_WARNING_THRESHOLD and not self.warning_2400_triggered:
            self.warning_2400_triggered = True
            alerts.append(f"RISK_WARNING_2400: Combined Intraday/Options MTM loss reached Rs {loss:.2f}")

        if loss >= self.policy.COMBINED_INTRADAY_OPTIONS_DAILY_RISK and not self.daily_loss_locked:
            self.daily_loss_locked = True
            alerts.append(f"DAILY_LOSS_LOCK_3000: Hard limit reached (Rs {loss:.2f}). New entries locked for session.")
        return alerts

    def _is_hedged_option_strategy(self, legs: List[OptionLeg]) -> bool:
        if not legs:
            return False
        short_legs = [leg for leg in legs if leg.side == Side.SELL]
        if not short_legs:
            return True  # Long-only option is inherently defined-risk
        long_legs = [leg for leg in legs if leg.side == Side.BUY]
        # Every short option type (CE/PE) must have a protective long leg of the same type with >= qty
        for opt_type in ("CE", "PE"):
            short_qty = sum(l.lots * l.lot_size for l in short_legs if l.option_type == opt_type)
            long_qty = sum(l.lots * l.lot_size for l in long_legs if l.option_type == opt_type)
            if short_qty > 0 and long_qty < short_qty:
                return False
        return True

    def validate_proposal(
        self,
        proposal: TradeProposal,
        market_data: MarketDataRecord,
        now_ist: datetime,
        is_market_holiday: bool = False,
    ) -> RiskValidationResult:
        # 1. Execution mode fail-closed
        if self.policy.EXECUTION_MODE != "PAPER_ONLY":
            return RiskValidationResult(False, "EXECUTION_MODE is not PAPER_ONLY. Fail-closed.")

        guard_err = self.check_portfolio_guardrails(proposal)
        if guard_err:
            return RiskValidationResult(False, guard_err)

        # 2. Calendar & Holiday check (never allow bypass even if caller omits is_market_holiday)
        from app.data.nse_calendar import is_nse_trading_day

        cal_ok, cal_reason = is_nse_trading_day(now_ist)
        if is_market_holiday or not cal_ok:
            return RiskValidationResult(False, cal_reason if not cal_ok else "Market holiday: trading blocked.")

        # 3. Data quality & staleness check
        if market_data.status not in (DataStatus.LIVE, DataStatus.DELAYED):
            return RiskValidationResult(False, f"Blocked due to {market_data.status.value} market data.")
        if market_data.delay_seconds > self.policy.MAX_DATA_STALENESS_SECONDS:
            return RiskValidationResult(False, f"Stale market data ({market_data.delay_seconds:.1f}s > {self.policy.MAX_DATA_STALENESS_SECONDS}s).")
        if market_data.ltp <= 0:
            return RiskValidationResult(False, "Invalid market quote: LTP must be positive.")
        if proposal.entry_price <= 0:
            return RiskValidationResult(False, "Invalid proposal: entry_price must be positive.")
        if proposal.asset_type in (AssetType.EQUITY_INTRADAY, AssetType.EQUITY_SWING) and market_data.symbol.upper() == proposal.symbol.upper():
            deviation = abs(proposal.entry_price - market_data.ltp) / market_data.ltp
            if deviation > self.policy.MAX_ENTRY_PRICE_DEVIATION_PCT:
                return RiskValidationResult(
                    False,
                    f"Entry price ₹{proposal.entry_price:.2f} deviates {deviation*100:.2f}% from live quote ₹{market_data.ltp:.2f} (max {self.policy.MAX_ENTRY_PRICE_DEVIATION_PCT*100:.0f}%).",
                )

        amounts = (market_data.ltp, proposal.entry_price, proposal.stop_loss,
                   proposal.target_price, proposal.proposed_risk)
        if not all(math.isfinite(x) and x > 0 for x in amounts):
            return RiskValidationResult(False, "Prices and proposed risk must be finite and positive.")
        if proposal.asset_type != AssetType.OPTIONS:
            direction = 1 if proposal.side == Side.BUY else -1
            if (proposal.target_price - proposal.entry_price) * direction <= 0:
                return RiskValidationResult(False, "Target must be on the profitable side of entry.")
        elif not math.isfinite(proposal.max_theoretical_loss or 0):
            return RiskValidationResult(False, "Invalid option loss.")

        # 4. Branch by bucket
        if proposal.asset_type in (AssetType.EQUITY_INTRADAY, AssetType.OPTIONS):
            return self._validate_intraday_or_options(proposal, now_ist)
        elif proposal.asset_type == AssetType.EQUITY_SWING:
            return self._validate_swing(proposal)
        return RiskValidationResult(False, f"Unknown asset type: {proposal.asset_type}")

    def _validate_intraday_or_options(self, proposal: TradeProposal, now_ist: datetime) -> RiskValidationResult:
        # Hard daily loss lock (never resets same session)
        if self.daily_loss_locked or self.intraday_options_daily_loss >= self.policy.COMBINED_INTRADAY_OPTIONS_DAILY_RISK:
            self.daily_loss_locked = True
            return RiskValidationResult(False, "Daily Rs 3,000 combined loss lock is active.")

        # 14:50 IST entry cutoff
        if now_ist.time() >= self.policy.INTRADAY_ENTRY_CUTOFF:
            return RiskValidationResult(False, "Intraday/Options entry cutoff (14:50 IST) passed.")

        # Cannot exceed remaining shared Rs 3,000 risk budget
        if proposal.proposed_risk <= 0:
            return RiskValidationResult(False, "Proposed risk must be positive.")
        if proposal.proposed_risk > self.policy.COMBINED_INTRADAY_OPTIONS_DAILY_RISK:
            return RiskValidationResult(False, "AI override blocked: proposed risk exceeds Rs 3,000 daily cap.")
        if proposal.proposed_risk > self.remaining_intraday_options_risk:
            return RiskValidationResult(
                False,
                f"Insufficient shared daily risk budget. Requested Rs {proposal.proposed_risk:.2f}, remaining Rs {self.remaining_intraday_options_risk:.2f}."
            )

        if proposal.asset_type == AssetType.OPTIONS:
            if not self._is_hedged_option_strategy(proposal.option_legs):
                return RiskValidationResult(False, "Unhedged short option position is strictly prohibited.")
            if proposal.max_theoretical_loss is None or proposal.max_theoretical_loss <= 0:
                return RiskValidationResult(False, "Options strategy must specify positive max_theoretical_loss.")
            if proposal.max_theoretical_loss > self.remaining_intraday_options_risk:
                return RiskValidationResult(False, f"Option max theoretical loss Rs {proposal.max_theoretical_loss:.2f} exceeds remaining daily budget.")
            total_lots = sum(l.lots for l in proposal.option_legs)
            charges = calculate_indian_charges("OPTIONS", proposal.entry_price * proposal.lot_size, proposal.entry_price * proposal.lot_size, orders_count=len(proposal.option_legs) * 2)
            self.intraday_options_allocated_risk += proposal.max_theoretical_loss
            return RiskValidationResult(True, "Approved (Options defined-risk)", approved_quantity=total_lots, allocated_risk=proposal.max_theoretical_loss, estimated_charges=charges["total_cost_with_slippage"])

        # Intraday Equity deterministic sizing
        risk_per_share = abs(proposal.entry_price - proposal.stop_loss)
        if risk_per_share <= 0:
            return RiskValidationResult(False, "Invalid stop-loss: stop_loss cannot equal entry_price.")
        if (proposal.side == Side.BUY and proposal.stop_loss >= proposal.entry_price) or (
            proposal.side == Side.SELL and proposal.stop_loss <= proposal.entry_price
        ):
            return RiskValidationResult(False, "Invalid stop-loss direction relative to entry.")

        qty = math.floor(proposal.proposed_risk / risk_per_share)
        if qty <= 0:
            return RiskValidationResult(False, "Calculated position size is zero.")

        actual_risk = qty * risk_per_share
        charges = calculate_indian_charges("EQUITY_INTRADAY", qty * proposal.entry_price, qty * proposal.target_price)
        self.intraday_options_allocated_risk += actual_risk
        return RiskValidationResult(True, "Approved (Intraday Equity)", approved_quantity=qty, allocated_risk=actual_risk, estimated_charges=charges["total_cost_with_slippage"])

    def _validate_swing(self, proposal: TradeProposal) -> RiskValidationResult:
        if proposal.proposed_risk > self.policy.SWING_MAX_RISK_PER_TRADE:
            return RiskValidationResult(False, "AI override blocked: swing risk exceeds Rs 3,000 per-trade cap.")

        risk_per_share = abs(proposal.entry_price - proposal.stop_loss)
        reward_per_share = abs(proposal.target_price - proposal.entry_price)
        if risk_per_share <= 0:
            return RiskValidationResult(False, "Invalid swing stop-loss.")
        if (
            (proposal.side == Side.BUY and (proposal.stop_loss >= proposal.entry_price or proposal.target_price <= proposal.entry_price))
            or (proposal.side == Side.SELL and (proposal.stop_loss <= proposal.entry_price or proposal.target_price >= proposal.entry_price))
        ):
            return RiskValidationResult(False, "Invalid swing SL/Target direction.")

        rr = reward_per_share / risk_per_share
        if rr < self.policy.SWING_MIN_RR:
            return RiskValidationResult(False, f"Swing R:R {rr:.2f} below minimum 1:{self.policy.SWING_MIN_RR:.0f}.")
        max_rr = getattr(self.policy, "SWING_MAX_RR", None)
        if max_rr is not None and rr > float(max_rr) + 1e-6:
            return RiskValidationResult(False, f"Swing R:R {rr:.2f} exceeds maximum 1:{float(max_rr):.0f}.")

        planned_risk = min(proposal.proposed_risk, self.policy.SWING_MAX_RISK_PER_TRADE)
        qty = math.floor(planned_risk / risk_per_share)
        if qty <= 0:
            return RiskValidationResult(False, "Calculated swing quantity is zero.")

        actual_risk = qty * risk_per_share
        if self.open_swing_risk + actual_risk > self.max_aggregate_swing_risk:
            return RiskValidationResult(
                False,
                f"Aggregate open swing risk limit (Rs {self.max_aggregate_swing_risk:.2f}) exceeded."
            )

        charges = calculate_indian_charges("EQUITY_SWING", qty * proposal.entry_price, qty * proposal.target_price)
        self.open_swing_risk += actual_risk
        return RiskValidationResult(True, f"Approved (Swing R:R 1:{rr:.2f})", approved_quantity=qty, allocated_risk=actual_risk, estimated_charges=charges["total_cost_with_slippage"])

    def trigger_emergency_stop(self, reason: str = "Manual emergency stop") -> None:
        self.emergency_stop_active = True
        self.emergency_stop_reason = reason

    def clear_emergency_stop(self) -> None:
        self.emergency_stop_active = False
        self.emergency_stop_reason = ""

    def record_trade_outcome(self, net_pnl: float, symbol: str = "") -> None:
        if symbol and symbol.upper() in self.open_positions_meta:
            self.open_positions_meta.pop(symbol.upper(), None)
        if net_pnl < 0:
            self.consecutive_losses += 1
        elif net_pnl > 0:
            self.consecutive_losses = 0

    def register_open_position(self, symbol: str, bucket: str, sector: str = "UNKNOWN") -> None:
        self.open_positions_meta[symbol.upper()] = {"bucket": bucket, "sector": sector.upper()}

    def check_session_window(self, now_ist: datetime) -> Optional[str]:
        from app.data.nse_calendar import is_nse_trading_day

        trading_day, reason = is_nse_trading_day(now_ist)
        if not trading_day:
            return reason or "NSE/BSE market holiday/weekend: trading closed."
        t = now_ist.time()
        if reason and "SPECIAL" in reason.upper():
            return None
        if t < time(9, 15) or t >= time(15, 30):
            return f"Outside NSE regular session (09:15-15:30 IST): {t.strftime('%H:%M')}."
        return None

    def check_portfolio_guardrails(
        self,
        proposal: TradeProposal,
        enforce_session: bool = False,
        now_ist: Optional[datetime] = None,
    ) -> Optional[str]:
        if self.emergency_stop_active:
            return f"Emergency stop active: {self.emergency_stop_reason}"
        if proposal.proposal_id in self.seen_proposal_ids:
            return f"Duplicate trade blocked for proposal_id={proposal.proposal_id}"
        sym = proposal.symbol.upper()
        if sym in self.open_positions_meta:
            return f"Duplicate position blocked: {sym} already has an open trade."
        if self.consecutive_losses >= self.max_consecutive_losses:
            return f"Consecutive-loss protection active ({self.consecutive_losses} consecutive losses)."
        if enforce_session and now_ist is not None:
            sess_err = self.check_session_window(now_ist)
            if sess_err:
                return sess_err
        intraday_open = sum(1 for m in self.open_positions_meta.values() if m["bucket"] != "EQUITY_SWING")
        swing_open = sum(1 for m in self.open_positions_meta.values() if m["bucket"] == "EQUITY_SWING")
        if proposal.asset_type == AssetType.EQUITY_SWING and swing_open >= self.max_concurrent_swing:
            return f"Max concurrent swing positions ({self.max_concurrent_swing}) reached."
        if proposal.asset_type != AssetType.EQUITY_SWING and intraday_open >= self.max_concurrent_intraday:
            return f"Max concurrent intraday/options positions ({self.max_concurrent_intraday}) reached."
        sector = str((proposal.trade_context or {}).get("sector") or "UNKNOWN").upper()
        if sector != "UNKNOWN":
            same_sec = sum(1 for m in self.open_positions_meta.values() if m["sector"] == sector)
            if same_sec >= self.max_same_sector_positions:
                return f"Correlation/sector limit reached for {sector} ({same_sec} open)."
        return None
