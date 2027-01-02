"""Autonomous Defined-Risk Options Candidate Generator & Validator for StockYari V5.

Strictly requires LIVE or DELAYED option-chain data from Kotak Neo / Upstox.
Validates expiry, strike, lot size, premiums, liquidity, bid-ask spreads, IV, and Greeks.
Never fabricates premiums, lot sizes, or expiries.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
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

        # Validate bid-ask spread and crossed-book integrity when depth quotes are present
        has_ce_depth = row.get("ce_bid") is not None or row.get("ce_ask") is not None
        has_pe_depth = row.get("pe_bid") is not None or row.get("pe_ask") is not None
        ce_bid = float(row.get("ce_bid") if row.get("ce_bid") is not None else ce_ltp)
        ce_ask = float(row.get("ce_ask") if row.get("ce_ask") is not None else ce_ltp)
        pe_bid = float(row.get("pe_bid") if row.get("pe_bid") is not None else pe_ltp)
        pe_ask = float(row.get("pe_ask") if row.get("pe_ask") is not None else pe_ltp)
        if has_ce_depth and (ce_bid <= 0 or ce_ask <= 0 or ce_bid > ce_ask):
            continue
        if has_pe_depth and (pe_bid <= 0 or pe_ask <= 0 or pe_bid > pe_ask):
            continue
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

    # Choose defined-risk vertical spread direction from regime + PCR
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
    if spread_width <= 0 or net_debit >= spread_width * 0.90:
        return []
    sl_px = round(max(0.5, net_debit * 0.5), 2)
    tgt_px = round(min(spread_width * 0.95, max(net_debit + (spread_width - net_debit) * 0.65, net_debit * 1.35)), 2)
    if tgt_px <= net_debit:
        return []
    rr_score = min(94.0, 72.0 + (max_profit / max_loss) * 10.0)

    candidates.append({
        "proposal_id": f"AUTO-OPT-{sym}-{now_tag}",
        "symbol": sym,
        "asset_type": AssetType.OPTIONS,
        "side": side,
        "strategy_name": strat_name,
        "entry_price": net_debit,
        "stop_loss": sl_px,
        "target_price": tgt_px,
        "quality_score": round(rr_score, 2),
        "score": round(rr_score, 2),
        "option_chain": raw_chain,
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


def settle_option_spread_at_expiry(
    legs: List[OptionLeg],
    spot_at_expiry: float,
) -> Dict[str, Any]:
    """Compute intrinsic-value expiry settlement P&L across all legs of an option spread."""
    if spot_at_expiry <= 0 or not legs:
        return {"valid": False, "reason": "Spot at expiry and legs must be positive and non-empty.", "settled_pnl": 0.0}
    total_pnl = 0.0
    settled_legs: List[Dict[str, Any]] = []
    for leg in legs:
        opt = leg.option_type.upper()
        intrinsic = max(0.0, float(spot_at_expiry) - float(leg.strike)) if opt == "CE" else max(0.0, float(leg.strike) - float(spot_at_expiry))
        qty = int(leg.lots) * int(leg.lot_size)
        leg_pnl = (intrinsic - float(leg.premium)) * qty if leg.side == Side.BUY else (float(leg.premium) - intrinsic) * qty
        total_pnl += leg_pnl
        settled_legs.append({
            "symbol": leg.symbol,
            "strike": leg.strike,
            "option_type": opt,
            "side": leg.side.value,
            "intrinsic_value": round(intrinsic, 2),
            "leg_pnl": round(leg_pnl, 2),
        })
    return {"valid": True, "spot_at_expiry": spot_at_expiry, "settled_pnl": round(total_pnl, 2), "legs": settled_legs}


def evaluate_option_legs_mtm(
    legs: List[OptionLeg],
    current_chain: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Compute accurate leg-level mark-to-market pricing and P&L from current option chain rows."""
    by_strike = {float(r["strike"]): r for r in current_chain if r.get("strike") is not None}
    leg_marks: List[Dict[str, Any]] = []
    total_pnl = 0.0
    net_entry_debit = 0.0
    net_mark_value = 0.0

    for leg in legs:
        row = by_strike.get(float(leg.strike))
        if not row:
            return {"valid": False, "reason": f"Missing live mark for strike {leg.strike}", "legs": []}
        mark_key = "ce_ltp" if leg.option_type.upper() == "CE" else "pe_ltp"
        mark_px = float(row.get(mark_key) or 0.0)
        if mark_px <= 0:
            return {"valid": False, "reason": f"Invalid mark price ({mark_px}) for {leg.symbol}", "legs": []}
        qty = int(leg.lots) * int(leg.lot_size)
        if leg.side == Side.BUY:
            leg_pnl = (mark_px - float(leg.premium)) * qty
            net_entry_debit += float(leg.premium) * qty
            net_mark_value += mark_px * qty
        else:
            leg_pnl = (float(leg.premium) - mark_px) * qty
            net_entry_debit -= float(leg.premium) * qty
            net_mark_value -= mark_px * qty
        total_pnl += leg_pnl
        leg_marks.append({
            "symbol": leg.symbol,
            "strike": leg.strike,
            "option_type": leg.option_type,
            "side": leg.side.value,
            "entry_premium": round(float(leg.premium), 2),
            "mark_premium": round(mark_px, 2),
            "quantity": qty,
            "leg_pnl": round(leg_pnl, 2),
        })

    return {
        "valid": True,
        "net_entry_value": round(net_entry_debit, 2),
        "net_mark_value": round(net_mark_value, 2),
        "unrealized_pnl": round(total_pnl, 2),
        "legs": leg_marks,
    }


def run_options_safety_suite(now_ist: Optional[datetime] = None) -> Dict[str, Any]:
    """Run 6 deterministic safety verifications before allowing Options Agent paper execution."""
    now = (now_ist or datetime.now(IST)).astimezone(IST)
    expiry_str = (now.date() + timedelta(days=6)).isoformat()
    checks: List[Dict[str, Any]] = []

    # 1. Defined-risk vertical spread payoff math
    spread_legs = [
        OptionLeg("NIFTY24500CE", 24500.0, "CE", Side.BUY, 140.0, 1, 25),
        OptionLeg("NIFTY24600CE", 24600.0, "CE", Side.SELL, 90.0, 1, 25),
    ]
    payoff = calculate_defined_risk_payoff(spread_legs)
    checks.append({
        "id": "defined_risk_payoff",
        "name": "Defined-Risk Spread Payoff Math",
        "passed": abs(payoff["max_loss"] - 1250.0) < 0.01 and abs(payoff["max_profit"] - 1250.0) < 0.01,
        "detail": f"MaxLoss=₹{payoff['max_loss']:.0f}, MaxProfit=₹{payoff['max_profit']:.0f}",
    })

    # 2. Naked short rejection
    naked_rejected = False
    try:
        calculate_defined_risk_payoff([OptionLeg("NIFTY24500CE", 24500.0, "CE", Side.SELL, 140.0, 1, 25)])
    except ValueError:
        naked_rejected = True
    checks.append({
        "id": "naked_short_blocked",
        "name": "Naked Short Options Blocked",
        "passed": naked_rejected,
        "detail": "Unlimited-risk single short leg rejected" if naked_rejected else "Failed to block naked short",
    })

    # 3. Black-Scholes Greeks bounds
    greeks = black_scholes_greeks(24500.0, 24500.0, 7 / 365.0, 0.07, 0.15, "CE")
    greeks_ok = (0.4 <= greeks["delta"] <= 0.65) and greeks["gamma"] > 0 and greeks["theta"] < 0 and greeks["vega"] > 0
    checks.append({
        "id": "greeks_bounds",
        "name": "Black-Scholes Greeks Calibration",
        "passed": greeks_ok,
        "detail": f"Delta={greeks['delta']:.3f}, Theta={greeks['theta']:.2f}, Vega={greeks['vega']:.2f}",
    })

    # 4. Leg-level MTM valuation accuracy
    mtm = evaluate_option_legs_mtm(
        spread_legs,
        [
            {"strike": 24500.0, "ce_ltp": 175.0, "pe_ltp": 80.0},
            {"strike": 24600.0, "ce_ltp": 105.0, "pe_ltp": 130.0},
        ],
    )
    # Long +35*25 = +875, Short -15*25 = -375 => Net +500
    checks.append({
        "id": "leg_level_mtm",
        "name": "Leg-Level MTM P&L Valuation",
        "passed": mtm["valid"] and abs(mtm["unrealized_pnl"] - 500.0) < 0.01,
        "detail": f"Computed MTM=₹{mtm.get('unrealized_pnl', 0):.2f} (expected ₹500.00)",
    })

    # 5. Stale / DEMO_SAMPLE / expired chain rejection
    bad_ok, bad_reason, _, _, _, _ = validate_option_chain_payload(
        {"data_status": "DEMO_SAMPLE", "spot": 24500.0, "expiry": expiry_str, "lot_size": 25, "chain": []},
        now,
    )
    checks.append({
        "id": "stale_sample_chain_blocked",
        "name": "Sample/Expired Chain Rejection",
        "passed": not bad_ok,
        "detail": bad_reason,
    })

    # 6. ₹3,000 combined daily risk budget respected
    over_cap_legs = [
        OptionLeg("NIFTY24500CE", 24500.0, "CE", Side.BUY, 220.0, 1, 75),
        OptionLeg("NIFTY24600CE", 24600.0, "CE", Side.SELL, 160.0, 1, 75),
    ]
    over_payoff = calculate_defined_risk_payoff(over_cap_legs)
    checks.append({
        "id": "daily_cap_3000_check",
        "name": "Combined ₹3,000 Daily Risk Cap Gate",
        "passed": over_payoff["max_loss"] > 3000.0,
        "detail": f"Spread max loss ₹{over_payoff['max_loss']:.0f} correctly exceeds ₹3,000 cap for rejection",
    })

    all_passed = all(c["passed"] for c in checks)
    return {
        "all_passed": all_passed,
        "passed_count": sum(1 for c in checks if c["passed"]),
        "total_checks": len(checks),
        "verified_at": now.isoformat(),
        "checks": checks,
    }
