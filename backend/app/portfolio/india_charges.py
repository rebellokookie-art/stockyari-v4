from dataclasses import dataclass
from typing import Any, Dict

@dataclass(frozen=True)
class ChargeSchedule:
    version: str
    effective_date: str
    brokerage_flat_per_order: float
    delivery_brokerage_flat: float
    stt_equity_intraday_sell: float
    stt_equity_delivery_both: float
    stt_futures_sell: float
    stt_options_sell: float
    nse_txn_equity: float
    nse_txn_futures: float
    nse_txn_options: float
    sebi_turnover: float
    stamp_equity_intraday_buy: float
    stamp_equity_delivery_buy: float
    stamp_options_buy: float
    gst_rate: float
    default_slippage_bps: float

# Effective April 1, 2026 (Budget 2026-27 F&O STT revision)
SCHEDULE_2026_04_01 = ChargeSchedule(
    version="2026.04.01",
    effective_date="2026-04-01",
    brokerage_flat_per_order=20.0,
    delivery_brokerage_flat=0.0,
    stt_equity_intraday_sell=0.00025,   # 0.025% sell side
    stt_equity_delivery_both=0.001,     # 0.1% buy & sell
    stt_futures_sell=0.0005,            # 0.05% sell side (Apr 2026)
    stt_options_sell=0.0015,            # 0.15% on sell premium (Apr 2026)
    nse_txn_equity=0.0000307,
    nse_txn_futures=0.0000173,
    nse_txn_options=0.0003503,
    sebi_turnover=0.000001,             # Rs 10 per crore
    stamp_equity_intraday_buy=0.00003,  # 0.003% buy side
    stamp_equity_delivery_buy=0.00015,  # 0.015% buy side
    stamp_options_buy=0.00003,          # 0.003% buy side
    gst_rate=0.18,
    default_slippage_bps=5.0,           # 5 bps simulated slippage
)

def _round_stt(value: float) -> float:
    return float(int(value + 0.5))

def calculate_indian_charges(
    segment: str,
    buy_value: float,
    sell_value: float,
    orders_count: int = 2,
    schedule: ChargeSchedule = SCHEDULE_2026_04_01,
    include_slippage: bool = True,
) -> Dict[str, Any]:
    turnover = buy_value + sell_value
    if segment == "EQUITY_INTRADAY":
        brokerage = min(schedule.brokerage_flat_per_order * orders_count, turnover * 0.0003)
        stt = _round_stt(sell_value * schedule.stt_equity_intraday_sell)
        exchange_txn = turnover * schedule.nse_txn_equity
        stamp = buy_value * schedule.stamp_equity_intraday_buy
    elif segment == "EQUITY_SWING":
        brokerage = schedule.delivery_brokerage_flat * orders_count
        stt = _round_stt(buy_value * schedule.stt_equity_delivery_both) + _round_stt(sell_value * schedule.stt_equity_delivery_both)
        exchange_txn = turnover * schedule.nse_txn_equity
        stamp = buy_value * schedule.stamp_equity_delivery_buy
    elif segment == "OPTIONS":
        brokerage = schedule.brokerage_flat_per_order * orders_count
        stt = _round_stt(sell_value * schedule.stt_options_sell)
        exchange_txn = turnover * schedule.nse_txn_options
        stamp = buy_value * schedule.stamp_options_buy
    else:
        raise ValueError(f"Unsupported segment: {segment}")

    sebi = turnover * schedule.sebi_turnover
    gst = (brokerage + exchange_txn + sebi) * schedule.gst_rate
    slippage = (turnover * (schedule.default_slippage_bps / 10000.0)) if include_slippage else 0.0
    statutory_total = brokerage + stt + exchange_txn + sebi + stamp + gst

    return {
        "schedule_version": schedule.version,
        "brokerage": round(brokerage, 2),
        "stt": round(stt, 2),
        "exchange_txn": round(exchange_txn, 2),
        "sebi": round(sebi, 2),
        "stamp_duty": round(stamp, 2),
        "gst": round(gst, 2),
        "slippage": round(slippage, 2),
        "total_charges": round(statutory_total, 2),
        "total_cost_with_slippage": round(statutory_total + slippage, 2),
    }
