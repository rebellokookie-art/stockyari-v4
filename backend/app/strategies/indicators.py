from typing import List, Dict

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
    window_g = gains[-period:]
    window_l = losses[-period:]
    avg_g = sum(window_g) / len(window_g)
    avg_l = sum(window_l) / len(window_l)
    if avg_l == 0:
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
    window = trs[-period:]
    return round(sum(window) / len(window), 4)

def vwap(prices: List[float], volumes: List[int]) -> float:
    total_vol = sum(volumes)
    if total_vol <= 0:
        return prices[-1] if prices else 0.0
    return round(sum(p * v for p, v in zip(prices, volumes)) / total_vol, 4)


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
    tr_sum = sum(tr_list[-period:])
    if tr_sum <= 0:
        return 15.0
    plus_di = 100.0 * sum(plus_dm[-period:]) / tr_sum
    minus_di = 100.0 * sum(minus_dm[-period:]) / tr_sum
    denom = plus_di + minus_di
    if denom <= 0:
        return 15.0
    return round(100.0 * abs(plus_di - minus_di) / denom, 2)


def supertrend(highs: List[float], lows: List[float], closes: List[float], period: int = 10, multiplier: float = 3.0) -> Dict[str, object]:
    n = min(len(highs), len(lows), len(closes))
    if n < period + 1:
        return {"value": closes[-1] if closes else 0.0, "direction": "NEUTRAL"}
    atr_val = atr(highs, lows, closes, period=period)
    hl2 = (highs[-1] + lows[-1]) / 2.0
    upper_band = hl2 + multiplier * atr_val
    lower_band = hl2 - multiplier * atr_val
    last_close = closes[-1]
    if last_close > upper_band:
        return {"value": round(lower_band, 2), "direction": "BULLISH"}
    if last_close < lower_band:
        return {"value": round(upper_band, 2), "direction": "BEARISH"}
    prev_close = closes[-2]
    direction = "BULLISH" if last_close >= prev_close else "BEARISH"
    return {"value": round(lower_band if direction == "BULLISH" else upper_band, 2), "direction": direction}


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
    if any(not all(map(math.isfinite, (l, c, h))) or not 0 < l <= c <= h
           for l, c, h in zip(lows, closes, highs)):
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
