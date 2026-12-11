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
