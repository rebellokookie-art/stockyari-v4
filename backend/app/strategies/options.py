import math
from typing import Dict, List, Optional


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def black_scholes_greeks(
    S: float,
    K: float,
    T: float,
    r: float,
    sigma: float,
    option_type: str = "CE",
    q: float = 0.0,
) -> Dict[str, float]:
    if T <= 0 or sigma <= 0 or S <= 0 or K <= 0:
        intrinsic = max(0.0, S - K) if option_type == "CE" else max(0.0, K - S)
        return {"price": intrinsic, "delta": 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0}

    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / (sigma * math.sqrt(T))
    d2 = d1 - sigma * math.sqrt(T)
    pdf_d1 = _norm_pdf(d1)

    if option_type == "CE":
        price = S * math.exp(-q * T) * _norm_cdf(d1) - K * math.exp(-r * T) * _norm_cdf(d2)
        delta = math.exp(-q * T) * _norm_cdf(d1)
        theta = (
            -(S * pdf_d1 * sigma * math.exp(-q * T)) / (2 * math.sqrt(T))
            - r * K * math.exp(-r * T) * _norm_cdf(d2)
        ) / 365.0
    else:
        price = K * math.exp(-r * T) * _norm_cdf(-d2) - S * math.exp(-q * T) * _norm_cdf(-d1)
        delta = math.exp(-q * T) * (_norm_cdf(d1) - 1.0)
        theta = (
            -(S * pdf_d1 * sigma * math.exp(-q * T)) / (2 * math.sqrt(T))
            + r * K * math.exp(-r * T) * _norm_cdf(-d2)
        ) / 365.0

    gamma = (pdf_d1 * math.exp(-q * T)) / (S * sigma * math.sqrt(T))
    vega = (S * math.exp(-q * T) * pdf_d1 * math.sqrt(T)) / 100.0
    return {
        "price": round(price, 2),
        "delta": round(delta, 4),
        "gamma": round(gamma, 6),
        "theta": round(theta, 2),
        "vega": round(vega, 2),
    }


def _bs_price(S: float, K: float, T: float, r: float, sigma: float, option_type: str, q: float = 0.0) -> float:
    sqrt_T = math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / (sigma * sqrt_T)
    d2 = d1 - sigma * sqrt_T
    if option_type == "CE":
        return S * math.exp(-q * T) * _norm_cdf(d1) - K * math.exp(-r * T) * _norm_cdf(d2)
    return K * math.exp(-r * T) * _norm_cdf(-d2) - S * math.exp(-q * T) * _norm_cdf(-d1)


def implied_volatility(
    market_price: float,
    S: float,
    K: float,
    T: float,
    r: float = 0.07,
    option_type: str = "CE",
    q: float = 0.0,
) -> Optional[float]:
    """Compute Black-Scholes implied volatility (%) from valid option inputs, or None if invalid."""
    if market_price <= 0 or S <= 0 or K <= 0 or T <= 0:
        return None
    opt = option_type.upper()
    if opt not in ("CE", "PE"):
        return None

    disc_S = S * math.exp(-q * T)
    disc_K = K * math.exp(-r * T)
    lower_bound = max(0.0, disc_S - disc_K) if opt == "CE" else max(0.0, disc_K - disc_S)
    upper_bound = disc_S if opt == "CE" else disc_K
    if market_price <= lower_bound or market_price >= upper_bound:
        return None

    low, high = 0.005, 3.0  # 0.5% to 300%
    p_low = _bs_price(S, K, T, r, low, opt, q)
    p_high = _bs_price(S, K, T, r, high, opt, q)
    if market_price < p_low or market_price > p_high:
        return None

    for _ in range(50):
        mid = 0.5 * (low + high)
        p_mid = _bs_price(S, K, T, r, mid, opt, q)
        if abs(p_mid - market_price) < 1e-4:
            return round(mid * 100.0, 2)
        if p_mid < market_price:
            low = mid
        else:
            high = mid
    return round(0.5 * (low + high) * 100.0, 2)


def analyze_option_chain(chain: List[Dict]) -> Dict:
    if not chain:
        raise ValueError("Option chain is empty or missing.")
    total_ce_oi = sum(row["ce_oi"] for row in chain)
    total_pe_oi = sum(row["pe_oi"] for row in chain)
    total_ce_vol = sum(row.get("ce_vol", 0) for row in chain)
    total_pe_vol = sum(row.get("pe_vol", 0) for row in chain)

    pcr_oi = round(total_pe_oi / total_ce_oi, 3) if total_ce_oi > 0 else 0.0
    pcr_vol = round(total_pe_vol / total_ce_vol, 3) if total_ce_vol > 0 else 0.0

    call_wall = max(chain, key=lambda r: r["ce_oi"])["strike"]
    put_wall = max(chain, key=lambda r: r["pe_oi"])["strike"]

    # Max Pain calculation
    strikes = [r["strike"] for r in chain]
    min_pain = float("inf")
    max_pain_strike = strikes[0]
    for s in strikes:
        pain = sum(max(0.0, s - r["strike"]) * r["ce_oi"] + max(0.0, r["strike"] - s) * r["pe_oi"] for r in chain)
        if pain < min_pain:
            min_pain = pain
            max_pain_strike = s

    return {
        "pcr_oi": pcr_oi,
        "pcr_vol": pcr_vol,
        "call_wall": call_wall,
        "put_wall": put_wall,
        "max_pain": max_pain_strike,
    }


def classify_buildup(price_change: float, oi_change: float) -> str:
    if price_change > 0 and oi_change > 0:
        return "LONG_BUILDUP"
    if price_change > 0 and oi_change < 0:
        return "SHORT_COVERING"
    if price_change < 0 and oi_change > 0:
        return "SHORT_BUILDUP"
    return "LONG_UNWINDING"
