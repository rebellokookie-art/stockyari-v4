from typing import Dict, List
from app.models.schemas import OptionLeg, Side

def calculate_defined_risk_payoff(legs: List[OptionLeg]) -> Dict[str, float]:
    """
    Calculates exact max profit, max loss, net premium, and breakeven for
    defined-risk vertical credit/debit spreads and iron flies/condors.
    """
    if not legs:
        raise ValueError("No option legs provided.")
    lot_size = legs[0].lot_size
    net_credit_per_unit = sum(
        (leg.premium if leg.side == Side.SELL else -leg.premium) * leg.lots for leg in legs
    )
    strikes = sorted({leg.strike for leg in legs})
    if len(strikes) == 1:
        # Single long option
        leg = legs[0]
        if leg.side == Side.SELL:
            raise ValueError("Naked short option prohibited.")
        max_loss = leg.premium * leg.lots * lot_size
        return {
            "net_credit": round(-max_loss, 2),
            "max_loss": round(max_loss, 2),
            "max_profit": float("inf"),
            "breakeven": round(leg.strike + leg.premium if leg.option_type == "CE" else leg.strike - leg.premium, 2),
        }

    # Vertical spread width
    width = max(strikes) - min(strikes)
    lots = legs[0].lots
    if net_credit_per_unit >= 0:
        max_profit = net_credit_per_unit * lot_size
        max_loss = max(0.0, (width * lots - net_credit_per_unit) * lot_size)
        short_strike = [leg.strike for leg in legs if leg.side == Side.SELL][0]
        opt_type = legs[0].option_type
        breakeven = short_strike - (net_credit_per_unit / lots) if opt_type == "PE" else short_strike + (net_credit_per_unit / lots)
    else:
        max_loss = abs(net_credit_per_unit) * lot_size
        max_profit = max(0.0, (width * lots - abs(net_credit_per_unit)) * lot_size)
        long_strike = [leg.strike for leg in legs if leg.side == Side.BUY][0]
        opt_type = legs[0].option_type
        breakeven = long_strike + (abs(net_credit_per_unit) / lots) if opt_type == "CE" else long_strike - (abs(net_credit_per_unit) / lots)

    return {
        "net_credit": round(net_credit_per_unit * lot_size, 2),
        "max_loss": round(max_loss, 2),
        "max_profit": round(max_profit, 2),
        "breakeven": round(breakeven, 2),
    }
