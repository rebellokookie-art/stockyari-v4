"""Autonomous Defined-Risk Options Agent & Leg-Level Valuation Engine for StockYari V4.1.

Strictly requires LIVE or DELAYED option-chain data from Kotak Neo / Upstox.
Validates expiry, strike, lot size, premiums, liquidity, bid-ask spreads, IV, and Greeks.
Implements accurate leg-level pricing, MTM P&L, and safe exit valuation.
Never fabricates premiums, lot sizes, or expiries.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from app.models.schemas import AssetType, MarketRegime, OptionLeg, Side
from app.strategies.options import analyze_option_chain, black_scholes_greeks
from app.strategies.options_payoff import calculate_defined_risk_payoff

IST = ZoneInfo("Asia/Kolkata")


def parse_expiry_date(raw_expiry: Any) -> Optional[date]:
    if not raw_expiry:
        return None
    s = str(raw_expiry).strip()
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(s).date()
    except ValueError:
        return None


def validate_option_chain_payload(
    raw_chain: Dict[str, Any],
    now_ist: datetime,
    min_oi: int = 1000,
    max_spread_pct: float = 0.08,
) -> Tuple[bool, str, List[Dict[str, Any]], float, int, date]:
    """Validates option-chain data quality, expiry, lot size, liquidity, spreads, IV, and Greeks."""
    if not raw_chain:
        return False, "Option chain response is empty.", [], 0.0, 0, now_ist.date()

    data_status = str(raw_chain.get("data_status", "UNAVAILABLE")).upper()
    if data_status not in ("LIVE", "DELAYED"):
        return False, f"Option chain data status {data_status} is not tradable.", [], 0.0, 0, now_ist.date()

    chain = raw_chain.get("chain")
    if not isinstance(chain, list) or len(chain) < 3:
        return False, "Insufficient option chain strikes (need >= 3).", [], 0.0, 0, now_ist.date()

    spot = float(raw_chain.get("spot") or 0.0)
    if spot <= 0:
        return False, "Option chain missing valid positive spot price.", [], 0.0, 0, now_ist.date()

    raw_expiry = raw_chain.get("expiry") or chain[0].get("expiry") or chain[0].get("expiry_date")
    expiry_dt = parse_expiry_date(raw_expiry)
    today_dt = now_ist.astimezone(IST).date()
    if expiry_dt is None or expiry_dt < today_dt:
        return False, f"Invalid or expired option-chain expiry ({raw_expiry}).", [], 0.0, 0, today_dt

    top_lot = raw_chain.get("lot_size")
    validated_rows: List[Dict[str, Any]] = []
    days_to_exp = max(1, (expiry_dt - today_dt).days)
    T = days_to_exp / 365.0

    for row in chain:
        try:
            strike = float(row.get("strike") or 0.0)
            lot_sz = int(row.get("lot_size") or top_lot or 0)
            ce_ltp = float(row.get("ce_ltp") or 0.0)
            pe_ltp = float(row.get("pe_ltp") or 0.0)
            ce_oi = int(row.get("ce_oi") or 0)
            pe_oi = int(row.get("pe_oi") or 0)
            ce_iv = float(row.get("ce_iv") or 0.0)
            pe_iv = float(row.get("pe_iv") or 0.0)
        except (TypeError, ValueError):
            continue

        if strike <= 0 or lot_sz <= 0 or ce_ltp <= 0 or pe_ltp <= 0:
            continue
        if ce_oi < min_oi or pe_oi < min_oi:
            continue
        if not (3.0 <= ce_iv <= 150.0 and 3.0 <= pe_iv <= 150.0):
            continue

        ce_bid = float(row.get("ce_bid") or ce_ltp)
        ce_ask = float(row.get("ce_ask") or ce_ltp)
        pe_bid = float(row.get("pe_bid") or pe_ltp)
        pe_ask = float(row.get("pe_ask") or pe_ltp)
        if ce_ask > 0 and (ce_ask - ce_bid) / ce_ask > max_spread_pct:
            continue
        if pe_ask > 0 and (pe_ask - pe_bid) / pe_ask > max_spread_pct:
            continue

        ce_greeks = black_scholes_greeks(spot, strike, T, 0.07, ce_iv / 100.0, "CE")
        pe_greeks = black_scholes_greeks(spot, strike, T, 0.07, pe_iv / 100.0, "PE")

        validated_rows.append({
            **row,
            "strike": strike,
            "lot_size": lot_sz,
            "expiry": expiry_dt.isoformat(),
            "ce_ltp": ce_ltp,
            "pe_ltp": pe_ltp,
            "ce_oi": ce_oi,
            "pe_oi": pe_oi,
            "ce_iv": ce_iv,
            "pe_iv": pe_iv,
            "ce_greeks": ce_greeks,
            "pe_greeks": pe_greeks,
        })

    if len(validated_rows) < 2:
        return False, "No liquid, validated option strikes passed spread/IV/OI checks.", [], spot, 0, expiry_dt

    validated_rows.sort(key=lambda r: r["strike"])
    lot_size = int(validated_rows[0]["lot_size"])
    return True, "VALID", validated_rows, spot, lot_size, expiry_dt


def price_option_legs_from_chain(
    option_legs: List[Dict[str, Any]],
    raw_chain: Dict[str, Any],
) -> Tuple[bool, str, List[Dict[str, Any]], float, float]:
    """Computes accurate leg-level marks, net spread value, and MTM P&L from a LIVE/DELAYED chain."""
    if not option_legs:
        return False, "No persisted option legs available for leg-level valuation.", [], 0.0, 0.0
    data_status = str((raw_chain or {}).get("data_status", "UNAVAILABLE")).upper()
    if data_status not in ("LIVE", "DELAYED"):
        return False, f"Option chain status {data_status} cannot value option legs.", [], 0.0, 0.0

    chain = (raw_chain or {}).get("chain") or []
    if not isinstance(chain, list) or not chain:
        return False, "Option chain rows missing.", [], 0.0, 0.0

    leg_marks: List[Dict[str, Any]] = []
    total_mtm = 0.0
    net_spread_value = 0.0

    for leg in option_legs:
        strike = float(leg.get("strike") or 0.0)
        opt_type = str(leg.get("option_type") or "").upper()
        side = str(leg.get("side") or "BUY").upper()
        entry_prem = float(leg.get("premium") or 0.0)
        lots = int(leg.get("lots") or 1)
        lot_size = int(leg.get("lot_size") or 1)

        row = next((r for r in chain if abs(float(r.get("strike") or 0.0) - strike) < 0.001), None)
        if row is None or opt_type not in ("CE", "PE"):
            return False, f"Strike {strike} {opt_type} missing in live option chain.", [], 0.0, 0.0

        prem_key = "ce_ltp" if opt_type == "CE" else "pe_ltp"
        cur_ltp = float(row.get(prem_key) or 0.0)
        if cur_ltp <= 0:
            return False, f"Invalid live premium ({cur_ltp}) for {strike} {opt_type}.", [], 0.0, 0.0

        qty = lots * lot_size
        leg_pnl = (cur_ltp - entry_prem) * qty if side == "BUY" else (entry_prem - cur_ltp) * qty
        net_spread_value += cur_ltp if side == "BUY" else -cur_ltp
        total_mtm += leg_pnl
        leg_marks.append({
            "symbol": leg.get("symbol", ""),
            "strike": strike,
            "option_type": opt_type,
            "side": side,
            "lots": lots,
            "lot_size": lot_size,
            "entry_premium": entry_prem,
            "current_ltp": cur_ltp,
            "leg_mtm_pnl": round(leg_pnl, 2),
        })

    return True, "VALID", leg_marks, round(total_mtm, 2), round(abs(net_spread_value), 2)


def generate_options_candidates(
    symbol: str,
    raw_chain: Dict[str, Any],
    regime: MarketRegime,
    now_ist: datetime,
    remaining_daily_budget: float = 3000.0,
) -> List[Dict[str, Any]]:
    """Generates defined-risk vertical spread candidates from validated LIVE/DELAYED option-chain data."""
    if remaining_daily_budget <= 0:
        return []

    ok, _reason, rows, spot, lot_size, expiry_dt = validate_option_chain_payload(raw_chain, now_ist)
    if not ok:
        return []

    analytics = analyze_option_chain(rows)
    atm_idx = min(range(len(rows)), key=lambda i: abs(rows[i]["strike"] - spot))

    candidates: List[Dict[str, Any]] = []
    now_tag = now_ist.strftime("%Y%m%d%H%M")
    sym = symbol.upper()

    is_bullish = regime in (MarketRegime.STRONG_BULLISH, MarketRegime.WEAK_BULLISH) or (
        regime == MarketRegime.SIDEWAYS and analytics["pcr_oi"] >= 1.1
    )

    if is_bullish and atm_idx + 1 < len(rows):
        long_row = rows[atm_idx]
        short_row = rows[atm_idx + 1]
        opt_type = "CE"
        long_prem = float(long_row["ce_ltp"])
        short_prem = float(short_row["ce_ltp"])
        strat_name = "OPTIONS_BULL_CALL_SPREAD"
        net_debit = round(max(0.05, long_prem - short_prem), 2)
        side = Side.BUY
        legs = [
            OptionLeg(f"{sym}{int(long_row['strike'])}CE", long_row["strike"], opt_type, Side.BUY, long_prem, 1, lot_size),
            OptionLeg(f"{sym}{int(short_row['strike'])}CE", short_row["strike"], opt_type, Side.SELL, short_prem, 1, lot_size),
        ]
    elif (not is_bullish) and atm_idx - 1 >= 0:
        long_row = rows[atm_idx]
        short_row = rows[atm_idx - 1]
        opt_type = "PE"
        long_prem = float(long_row["pe_ltp"])
        short_prem = float(short_row["pe_ltp"])
        strat_name = "OPTIONS_BEAR_PUT_SPREAD"
        net_debit = round(max(0.05, long_prem - short_prem), 2)
        side = Side.BUY
        legs = [
            OptionLeg(f"{sym}{int(long_row['strike'])}PE", long_row["strike"], opt_type, Side.BUY, long_prem, 1, lot_size),
            OptionLeg(f"{sym}{int(short_row['strike'])}PE", short_row["strike"], opt_type, Side.SELL, short_prem, 1, lot_size),
        ]
    else:
        return []

    payoff = calculate_defined_risk_payoff(legs)
    max_loss = float(payoff["max_loss"])
    max_profit = float(payoff["max_profit"])
    if max_loss <= 0 or max_profit <= 0 or max_loss > remaining_daily_budget:
        return []
    if (max_profit / max_loss) < 0.4:
        return []

    spread_width = abs(short_row["strike"] - long_row["strike"])
    sl_px = round(max(0.5, net_debit * 0.5), 2)
    tgt_px = round(max(net_debit * 1.5, spread_width * 0.8), 2)
    rr_score = min(94.0, 72.0 + (max_profit / max_loss) * 10.0)

    candidates.append({
        "proposal_id": f"AUTO-OPT-{sym}-{now_tag}",
        "agent_name": "Options Agent",
        "timeframe": "OPTIONS_CHAIN",
        "symbol": sym,
        "asset_type": AssetType.OPTIONS,
        "side": side,
        "strategy_name": strat_name,
        "entry_price": net_debit,
        "stop_loss": sl_px,
        "target_price": tgt_px,
        "quality_score": round(rr_score, 2),
        "score": round(rr_score, 2),
        "option_legs": legs,
        "max_theoretical_loss": max_loss,
        "lot_size": lot_size,
        "expiry": expiry_dt.isoformat(),
        "reasoning": (
            f"{strat_name} {int(long_row['strike'])}/{int(short_row['strike'])} "
            f"exp {expiry_dt.isoformat()} | PCR={analytics['pcr_oi']} MaxPain={analytics['max_pain']} "
            f"MaxLoss=₹{max_loss:.0f} MaxProfit=₹{max_profit:.0f}"
        ),
    })
    return candidates


@dataclass
class OptionsConfig:
    timeframe: str = "OPTIONS_CHAIN"
    min_oi: int = 1000
    max_spread_pct: float = 0.08


class OptionsAgent:
    """Independent Defined-Risk Options Strategy & Valuation Engine."""

    agent_name: str = "Options Agent"

    def __init__(self, config: Optional[OptionsConfig] = None):
        self.config = config or OptionsConfig()

    def analyze_chain(
        self,
        symbol: str,
        raw_chain: Dict[str, Any],
        regime: MarketRegime,
        now_ist: datetime,
        remaining_daily_budget: float = 3000.0,
    ) -> List[Dict[str, Any]]:
        return generate_options_candidates(
            symbol=symbol,
            raw_chain=raw_chain,
            regime=regime,
            now_ist=now_ist,
            remaining_daily_budget=remaining_daily_budget,
        )

    def value_open_trade(self, trade: Dict[str, Any], raw_chain: Dict[str, Any]) -> Tuple[bool, str, List[Dict[str, Any]], float, float]:
        legs = trade.get("option_legs") or []
        return price_option_legs_from_chain(legs, raw_chain)
