from datetime import date, datetime
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def ema(values: List[float], period: int) -> float:
    if not values or period <= 0:
        return 0.0
    k = 2.0 / (period + 1)
    e = values[0]
    for v in values[1:]:
        e = v * k + e * (1.0 - k)
    return round(e, 4)


def rsi(closes: List[float], period: int = 14) -> float:
    if len(closes) < 2:
        return 50.0
    gains, losses = [], []
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))
    if len(gains) <= period:
        avg_g = sum(gains) / len(gains)
        avg_l = sum(losses) / len(losses)
    else:
        avg_g = sum(gains[:period]) / period
        avg_l = sum(losses[:period]) / period
        for g, loss_v in zip(gains[period:], losses[period:], strict=False):
            avg_g = ((avg_g * (period - 1)) + g) / period
            avg_l = ((avg_l * (period - 1)) + loss_v) / period
    if avg_g == 0.0 and avg_l == 0.0:
        return 50.0
    if avg_l == 0.0:
        return 100.0
    rs = avg_g / avg_l
    return round(100.0 - (100.0 / (1.0 + rs)), 2)


def atr(highs: List[float], lows: List[float], closes: List[float], period: int = 14) -> float:
    if len(highs) < 2:
        return 0.0
    trs = []
    for i in range(1, len(highs)):
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        trs.append(tr)
    if len(trs) <= period:
        return round(sum(trs) / len(trs), 4)
    val = sum(trs[:period]) / period
    for tr in trs[period:]:
        val = ((val * (period - 1)) + tr) / period
    return round(val, 4)


def vwap(
    prices: List[float],
    volumes: List[int],
    timestamps: Optional[List[str]] = None,
    now_ist: Optional[datetime] = None,
) -> float:
    if timestamps and len(timestamps) == len(prices):
        parsed_dates: List[Optional[date]] = []
        for ts in timestamps:
            try:
                dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
                parsed_dates.append((dt.replace(tzinfo=IST) if dt.tzinfo is None else dt.astimezone(IST)).date())
            except Exception:
                parsed_dates.append(None)
        target_date = (
            now_ist.astimezone(IST).date()
            if now_ist is not None
            else next((d for d in reversed(parsed_dates) if d is not None), None)
        )
        if target_date is not None:
            sess_pairs = [(p, v) for p, v, d in zip(prices, volumes, parsed_dates, strict=False) if d == target_date]
            if sess_pairs:
                prices = [p for p, _ in sess_pairs]
                volumes = [v for _, v in sess_pairs]
    total_vol = sum(volumes)
    if total_vol <= 0:
        return prices[-1] if prices else 0.0
    return round(sum(p * v for p, v in zip(prices, volumes, strict=False)) / total_vol, 4)


def macd(closes: List[float], fast: int = 12, slow: int = 26, signal: int = 9) -> Dict[str, float]:
    if len(closes) < slow:
        return {"macd": 0.0, "signal": 0.0, "hist": 0.0}
    macd_series: List[float] = []
    for idx in range(slow, len(closes) + 1):
        sub = closes[:idx]
        macd_series.append(ema(sub, fast) - ema(sub, slow))
    macd_val = macd_series[-1]
    sig_val = ema(macd_series, signal) if len(macd_series) >= signal else macd_val
    return {"macd": round(macd_val, 4), "signal": round(sig_val, 4), "hist": round(macd_val - sig_val, 4)}


def bollinger_bands(closes: List[float], period: int = 20, num_std: float = 2.0) -> Dict[str, float]:
    if not closes:
        return {"upper": 0.0, "middle": 0.0, "lower": 0.0, "width_pct": 0.0}
    window = closes[-period:] if len(closes) >= period else closes
    mid = sum(window) / len(window)
    var = sum((x - mid) ** 2 for x in window) / len(window)
    std = var ** 0.5
    upper = mid + num_std * std
    lower = mid - num_std * std
    width_pct = ((upper - lower) / mid * 100.0) if mid > 0 else 0.0
    return {"upper": round(upper, 4), "middle": round(mid, 4), "lower": round(lower, 4), "width_pct": round(width_pct, 3)}


def adx(highs: List[float], lows: List[float], closes: List[float], period: int = 14) -> float:
    n = min(len(highs), len(lows), len(closes))
    if n < period + 2:
        return 18.0
    plus_dm, minus_dm, tr_list = [], [], []
    for i in range(1, n):
        up_move = highs[i] - highs[i - 1]
        down_move = lows[i - 1] - lows[i]
        plus_dm.append(up_move if up_move > down_move and up_move > 0 else 0.0)
        minus_dm.append(down_move if down_move > up_move and down_move > 0 else 0.0)
        tr_list.append(max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])))

    sm_tr = sum(tr_list[:period])
    sm_pdm = sum(plus_dm[:period])
    sm_mdm = sum(minus_dm[:period])
    if sm_tr <= 0:
        return 15.0

    dx_list: List[float] = []
    for idx in range(period, len(tr_list) + 1):
        if idx > period:
            i = idx - 1
            sm_tr = sm_tr - (sm_tr / period) + tr_list[i]
            sm_pdm = sm_pdm - (sm_pdm / period) + plus_dm[i]
            sm_mdm = sm_mdm - (sm_mdm / period) + minus_dm[i]
        if sm_tr <= 0:
            continue
        p_di = 100.0 * sm_pdm / sm_tr
        m_di = 100.0 * sm_mdm / sm_tr
        denom = p_di + m_di
        if denom > 0:
            dx_list.append(100.0 * abs(p_di - m_di) / denom)

    if not dx_list:
        return 15.0
    if len(dx_list) <= period:
        return round(sum(dx_list) / len(dx_list), 2)
    adx_val = sum(dx_list[:period]) / period
    for dx_v in dx_list[period:]:
        adx_val = ((adx_val * (period - 1)) + dx_v) / period
    return round(adx_val, 2)


def supertrend(highs: List[float], lows: List[float], closes: List[float], period: int = 10, multiplier: float = 3.0) -> Dict[str, object]:
    n = min(len(highs), len(lows), len(closes))
    if n < period + 1:
        return {"value": closes[-1] if closes else 0.0, "direction": "NEUTRAL"}
    trs = [0.0]
    for i in range(1, n):
        trs.append(max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])))
    atr_series = [0.0] * n
    seed_atr = sum(trs[1 : period + 1]) / period
    atr_series[period] = seed_atr
    for i in range(period + 1, n):
        atr_series[i] = ((atr_series[i - 1] * (period - 1)) + trs[i]) / period

    final_ub = [0.0] * n
    final_lb = [0.0] * n
    st_val = [0.0] * n
    st_dir = ["BULLISH"] * n

    for i in range(period, n):
        hl2 = (highs[i] + lows[i]) / 2.0
        basic_ub = hl2 + multiplier * atr_series[i]
        basic_lb = hl2 - multiplier * atr_series[i]
        if i == period:
            final_ub[i] = basic_ub
            final_lb[i] = basic_lb
            st_dir[i] = "BULLISH" if closes[i] >= hl2 else "BEARISH"
            st_val[i] = final_lb[i] if st_dir[i] == "BULLISH" else final_ub[i]
        else:
            prev_ub = final_ub[i - 1]
            prev_lb = final_lb[i - 1]
            final_ub[i] = basic_ub if (basic_ub < prev_ub or closes[i - 1] > prev_ub) else prev_ub
            final_lb[i] = basic_lb if (basic_lb > prev_lb or closes[i - 1] < prev_lb) else prev_lb
            prev_st = st_val[i - 1]
            if prev_st == prev_ub:
                if closes[i] <= final_ub[i]:
                    st_val[i] = final_ub[i]
                    st_dir[i] = "BEARISH"
                else:
                    st_val[i] = final_lb[i]
                    st_dir[i] = "BULLISH"
            else:
                if closes[i] >= final_lb[i]:
                    st_val[i] = final_lb[i]
                    st_dir[i] = "BULLISH"
                else:
                    st_val[i] = final_ub[i]
                    st_dir[i] = "BEARISH"

    return {"value": round(st_val[-1], 2), "direction": st_dir[-1]}


def relative_volume(volumes: List[int], lookback: int = 20) -> float:
    if len(volumes) < 2:
        return 1.0
    hist = volumes[:-1][-lookback:]
    avg = sum(hist) / len(hist) if hist else 0.0
    if avg <= 0:
        return 1.0
    return round(volumes[-1] / avg, 2)


def support_resistance(highs: List[float], lows: List[float], lookback: int = 20) -> Dict[str, float]:
    if not highs or not lows:
        return {"support": 0.0, "resistance": 0.0}
    return {
        "support": round(min(lows[-lookback:]), 2),
        "resistance": round(max(highs[-lookback:]), 2),
    }


def detect_false_breakout(highs: List[float], lows: List[float], closes: List[float], lookback: int = 15) -> bool:
    """Detects bull/bear trap: price pierced recent range extreme but closed back inside."""
    if len(closes) < lookback + 2:
        return False
    prev_res = max(highs[-(lookback + 1):-1])
    prev_sup = min(lows[-(lookback + 1):-1])
    bull_trap = highs[-1] > prev_res and closes[-1] < prev_res
    bear_trap = lows[-1] < prev_sup and closes[-1] > prev_sup
    return bull_trap or bear_trap


def market_features(candles, ltp, status, timeframe):
    """Same causal input for API strategy previews and the autonomous worker."""
    import math
    if status not in ('LIVE', 'DELAYED') or len(candles) < 20:
        return {}
    try:
        closes = [float(c['close']) for c in candles]
        highs = [float(c['high']) for c in candles]
        lows = [float(c['low']) for c in candles]
        volumes = [int(c['volume']) for c in candles]
    except (KeyError, ValueError, TypeError, OverflowError):
        return {}
    if not math.isfinite(ltp) or ltp <= 0 or min(volumes) < 0 or not sum(volumes[-20:]):
        return {}
    if any(not all(map(math.isfinite, (low_px, c, h))) or not 0 < low_px <= c <= h
           for low_px, c, h in zip(lows, closes, highs, strict=False)):
        return {}
    bands = bollinger_bands(closes)
    return {
        'ltp': ltp, 'data_status': status, 'timeframe': timeframe,
        'ema20': ema(closes, 20), 'ema50': ema(closes, min(50, len(closes))),
        'rsi14': rsi(closes), 'atr14': atr(highs, lows, closes),
        'adx14': adx(highs, lows, closes), 'vwap': vwap(closes[-20:], volumes[-20:]),
        'rvol': relative_volume(volumes), 'macd_hist': macd(closes)['hist'],
        'supertrend_direction': supertrend(highs, lows, closes)['direction'],
        'bb_upper': bands['upper'], 'bb_lower': bands['lower'],
        **support_resistance(highs[:-1], lows[:-1]),
        'false_breakout': detect_false_breakout(highs, lows, closes),
    }
