from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Tuple
from app.models.schemas import (
    AssetType, DataStatus, MarketDataRecord, MarketRegime, OptionLeg, Side, TradeProposal
)
from app.portfolio.india_charges import calculate_indian_charges

class MarketResearchAgent:
    """1. Evaluates data freshness/completeness and classifies market regime."""

    def evaluate_market(self, quotes: Dict[str, MarketDataRecord], nifty_change_pct: Optional[float], vix: Optional[float]) -> Tuple[MarketRegime, bool, str]:
        if not quotes:
            return MarketRegime.UNCERTAIN, False, "No market quotes available."
        for sym, rec in quotes.items():
            if rec.status == DataStatus.SAMPLE:
                return MarketRegime.UNCERTAIN, False, f"Sample data for {sym}."
            # One stale or delisted stock only blocks itself, at execution. A bad benchmark blocks everything.
            if sym in ("NIFTY", "INDIAVIX"):
                if rec.status == DataStatus.INVALID:
                    return MarketRegime.UNCERTAIN, False, f"Invalid data for {sym}."
                if rec.delay_seconds > 15.0:
                    return MarketRegime.UNCERTAIN, False, f"Stale data for {sym} ({rec.delay_seconds:.1f}s)."

        if vix is None or vix <= 0:
            return MarketRegime.UNCERTAIN, False, "Live India VIX unavailable; blocking new entries."
        if nifty_change_pct is None:
            return MarketRegime.UNCERTAIN, False, "NIFTY change unavailable; blocking new entries."
        if vix > 22.0:
            return MarketRegime.HIGH_VOLATILITY, True, "Elevated India VIX."
        if nifty_change_pct >= 0.8:
            return MarketRegime.STRONG_BULLISH, True, "Strong bullish momentum."
        if nifty_change_pct >= 0.2:
            return MarketRegime.WEAK_BULLISH, True, "Mild bullish drift."
        if nifty_change_pct <= -0.8:
            return MarketRegime.STRONG_BEARISH, True, "Strong bearish trend."
        if nifty_change_pct <= -0.2:
            return MarketRegime.WEAK_BEARISH, True, "Mild bearish drift."
        return MarketRegime.SIDEWAYS, True, "Range-bound market."

class StrategySelectionAgent:
    """2. Scans enabled strategies and ranks qualifying setups."""

    def scan_and_rank(
        self,
        candidates: List[Dict],
        regime: MarketRegime,
        intraday_enabled: bool,
        options_enabled: bool,
        swing_enabled: bool,
    ) -> List[Dict]:
        filtered = []
        for c in candidates:
            atype = c["asset_type"]
            if atype == AssetType.EQUITY_INTRADAY and not intraday_enabled:
                continue
            if atype == AssetType.OPTIONS and not options_enabled:
                continue
            if atype == AssetType.EQUITY_SWING and not swing_enabled:
                continue
            if c.get("quality_score", 0) >= 70:
                filtered.append(c)
        return sorted(filtered, key=lambda x: x["quality_score"], reverse=True)

class CapitalAllocationAgent:
    """
    3. Dynamically allocates the shared Rs 3,000 intraday/options daily risk budget
       and separate Rs 3,000 per-trade swing budget.
    """

    def allocate(
        self,
        ranked_setups: List[Dict],
        remaining_daily_budget: float,
        remaining_swing_budget: float,
        regime: MarketRegime,
    ) -> List[TradeProposal]:
        proposals: List[TradeProposal] = []
        daily_left = remaining_daily_budget
        swing_left = remaining_swing_budget

        # Separate daily (intraday + options) vs swing
        daily_setups = [s for s in ranked_setups if s["asset_type"] in (AssetType.EQUITY_INTRADAY, AssetType.OPTIONS)]
        swing_setups = [s for s in ranked_setups if s["asset_type"] == AssetType.EQUITY_SWING]

        # Dynamic proportional allocation across top daily setups (cap count so each receives >= ₹250)
        max_slots = max(1, min(5, int(daily_left // 300.0) or 1))
        daily_setups = daily_setups[:max_slots]
        if daily_setups and daily_left > 0:
            total_score = sum(s["quality_score"] for s in daily_setups)
            for s in daily_setups:
                if daily_left <= 0:
                    break
                weight = s["quality_score"] / total_score
                desired = round(min(daily_left, remaining_daily_budget * weight), 2)
                if s["asset_type"] == AssetType.OPTIONS:
                    max_loss = s.get("max_theoretical_loss", desired)
                    if max_loss > daily_left:
                        continue
                    alloc = max_loss
                else:
                    alloc = min(desired, s.get("max_risk_inr", desired))
                if alloc < 250.0:
                    continue
                proposals.append(TradeProposal(
                    proposal_id=s["proposal_id"],
                    symbol=s["symbol"],
                    asset_type=s["asset_type"],
                    side=s["side"],
                    strategy_name=s["strategy_name"],
                    entry_price=s["entry_price"],
                    stop_loss=s["stop_loss"],
                    target_price=s["target_price"],
                    proposed_risk=alloc,
                    market_regime=regime,
                    reasoning=s.get("reasoning", "Autonomous AI allocation"),
                    option_legs=s.get("option_legs", []),
                    max_theoretical_loss=s.get("max_theoretical_loss"),
                    lot_size=s.get("lot_size", 1),
                    target_2=s.get("target_2"),
                    trade_context=s.get("trade_context") or {},
                ))
                daily_left -= alloc

        # Swing allocation (separate Rs 3,000 per trade bucket)
        for s in swing_setups:
            if swing_left < 3000.0:
                break
            proposals.append(TradeProposal(
                proposal_id=s["proposal_id"],
                symbol=s["symbol"],
                asset_type=AssetType.EQUITY_SWING,
                side=s["side"],
                strategy_name=s["strategy_name"],
                entry_price=s["entry_price"],
                stop_loss=s["stop_loss"],
                target_price=s["target_price"],
                proposed_risk=3000.0,
                market_regime=regime,
                reasoning=s.get("reasoning", "Autonomous Swing allocation"),
                target_2=s.get("target_2"),
                trade_context=s.get("trade_context") or {},
            ))
            swing_left -= 3000.0

        return proposals

class PortfolioManagementAndLearningAgent:
    """
    5. Deterministic SL/Target monitoring, AI stop-loosening guard,
       daily P&L calculation, and post-market learning report.
    """

    def validate_stop_adjustment(self, side: Side, entry: float, original_sl: float, proposed_new_sl: float) -> Tuple[bool, str]:
        """AI cannot loosen an existing stop in a way that increases original approved risk."""
        original_risk = abs(entry - original_sl)
        new_risk = abs(entry - proposed_new_sl)
        if new_risk > original_risk:
            return False, f"Blocked: proposed SL {proposed_new_sl} increases risk from {original_risk:.2f} to {new_risk:.2f}."
        if side == Side.BUY and proposed_new_sl < original_sl:
            return False, "Blocked: cannot lower stop-loss on LONG position."
        if side == Side.SELL and proposed_new_sl > original_sl:
            return False, "Blocked: cannot raise stop-loss on SHORT position."
        return True, "Trailing stop tightening approved."

    def check_deterministic_exit(self, trade: Dict, current_ltp: float) -> Optional[str]:
        side = trade["side"]
        sl = trade["stop_loss"]
        tgt = trade["target_price"]
        if side == "BUY":
            if current_ltp <= sl:
                return "STOP_LOSS_HIT"
            if current_ltp >= tgt:
                return "TARGET_HIT"
        else:
            if current_ltp >= sl:
                return "STOP_LOSS_HIT"
            if current_ltp <= tgt:
                return "TARGET_HIT"
        return None

    def compute_closed_trade_pnl(self, trade: Dict, exit_price: float) -> Dict[str, float]:
        qty = trade["quantity"]
        entry = trade["entry_price"]
        side = trade["side"]
        gross = (exit_price - entry) * qty if side == "BUY" else (entry - exit_price) * qty
        buy_val = entry * qty if side == "BUY" else exit_price * qty
        sell_val = exit_price * qty if side == "BUY" else entry * qty
        charges_info = calculate_indian_charges(trade["asset_type"], buy_val, sell_val)
        net = gross - charges_info["total_cost_with_slippage"]
        return {
            "gross_pnl": round(gross, 2),
            "charges": round(charges_info["total_cost_with_slippage"], 2),
            "net_pnl": round(net, 2),
        }

    def generate_eod_learning_report(self, all_trades: List[Dict]) -> Dict:
        closed = [t for t in all_trades if t["status"] != "OPEN"]
        open_swing = [t for t in all_trades if t["status"] == "OPEN" and t["asset_type"] == "EQUITY_SWING"]
        wins = [t for t in closed if t["net_pnl"] > 0]
        losses = [t for t in closed if t["net_pnl"] <= 0]
        total_gross = round(sum(t["gross_pnl"] for t in closed), 2)
        total_charges = round(sum(t["charges"] for t in closed), 2)
        total_net = round(sum(t["net_pnl"] for t in closed), 2)
        win_rate = round((len(wins) / len(closed)) * 100.0, 2) if closed else 0.0

        return {
            "closed_trades": len(closed),
            "open_swing_positions": len(open_swing),
            "win_rate_pct": win_rate,
            "total_gross_pnl": total_gross,
            "total_charges_and_slippage": total_charges,
            "total_net_pnl": total_net,
            "lesson": "Maintain dynamic risk split; avoid low-RVOL chop." if total_net >= 0 else "Tighten conviction threshold for next session.",
        }
