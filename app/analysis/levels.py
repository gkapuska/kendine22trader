from math import isfinite


def ema(values, period):
    if len(values) < period:
        return None
    alpha = 2.0 / (period + 1)
    value = sum(values[:period]) / period
    for item in values[period:]:
        value = alpha * item + (1 - alpha) * value
    return value


def atr(candles, period=14):
    if len(candles) < period + 1:
        return None
    trs = []
    for prev, cur in zip(candles[-period-1:-1], candles[-period:]):
        trs.append(max(cur["high"] - cur["low"],
                       abs(cur["high"] - prev["close"]),
                       abs(cur["low"] - prev["close"])))
    return sum(trs) / len(trs)


def liquidity_levels(candles, price):
    """Technical liquidity proxies, not exchange-reported liquidation prices."""
    closes = [c["close"] for c in candles]
    candidates = []
    for period, label in ((20, "EMA20"), (50, "EMA50"), (100, "EMA100")):
        value = ema(closes, period)
        if value and isfinite(value):
            candidates.append({"price": value, "label": label, "kind": "ema"})

    # Confirmed swing points (two candles on either side).
    for i in range(max(2, len(candles) - 100), len(candles) - 2):
        window = candles[i-2:i+3]
        candle = candles[i]
        if candle["high"] == max(x["high"] for x in window):
            candidates.append({"price": candle["high"], "label": "Swing tepe", "kind": "resistance"})
        if candle["low"] == min(x["low"] for x in window):
            candidates.append({"price": candle["low"], "label": "Swing dip", "kind": "support"})

    # Approximate order blocks: last opposite candle before a wide displacement.
    volatility = atr(candles, 14) or 0
    if volatility:
        for i in range(max(1, len(candles) - 35), len(candles) - 1):
            base, impulse = candles[i-1], candles[i]
            body = abs(impulse["close"] - impulse["open"])
            if body < 1.5 * volatility:
                continue
            if impulse["close"] > impulse["open"] and base["close"] < base["open"]:
                candidates.append({"price": (base["open"] + base["low"]) / 2,
                                   "label": "Talep OB", "kind": "support"})
            elif impulse["close"] < impulse["open"] and base["close"] > base["open"]:
                candidates.append({"price": (base["open"] + base["high"]) / 2,
                                   "label": "Arz OB", "kind": "resistance"})

    # Merge nearby prices into zones; keep the closest representative.
    candidates.sort(key=lambda x: x["price"])
    merged = []
    for item in candidates:
        if item["price"] <= 0:
            continue
        if merged and abs(item["price"] / merged[-1]["price"] - 1) <= 0.0025:
            merged[-1]["price"] = (merged[-1]["price"] + item["price"]) / 2
            if item["label"] not in merged[-1]["label"]:
                merged[-1]["label"] += " + " + item["label"]
        else:
            merged.append(dict(item))
    below = sorted((x for x in merged if x["price"] < price), key=lambda x: price-x["price"])
    above = sorted((x for x in merged if x["price"] > price), key=lambda x: x["price"]-price)
    return {
        "support": below[0] if below else None,
        "resistance": above[0] if above else None,
        "levels_below": below[:3],
        "levels_above": above[:3],
        "atr": volatility or None,
    }


def fibonacci_levels(candles, current_price, side='LONG', lookback=80):
    rows = list(candles or [])[-lookback:]
    side = str(side).upper()
    if side not in ('LONG', 'SHORT') or len(rows) < 10 or current_price <= 0:
        return None
    highs = [float(c.get('high', 0) or 0) for c in rows]
    lows = [float(c.get('low', 0) or 0) for c in rows]
    if min(lows) <= 0:
        return None
    if side == 'LONG':
        low_i = min(range(len(lows)), key=lows.__getitem__)
        if low_i >= len(rows) - 3: return None
        high_i = low_i + max(range(len(highs[low_i:])), key=lambda j: highs[low_i + j])
        swing_low, swing_high = lows[low_i], highs[high_i]
    else:
        high_i = max(range(len(highs)), key=highs.__getitem__)
        if high_i >= len(rows) - 3: return None
        low_i = high_i + min(range(len(lows[high_i:])), key=lambda j: lows[high_i + j])
        swing_high, swing_low = highs[high_i], lows[low_i]
    span = swing_high - swing_low
    if span <= 0 or span / max(swing_low, 1e-12) < 0.005: return None
    ratios = (0.236, 0.382, 0.500, 0.618, 0.786)
    extensions = (1.272, 1.414, 1.618, 2.000, 2.618)
    if side == 'LONG':
        retracements = [{'ratio': x, 'price': swing_high - span*x} for x in ratios]
        extension_levels = [{'ratio': x, 'price': swing_low + span*x} for x in extensions]
    else:
        retracements = [{'ratio': x, 'price': swing_low + span*x} for x in ratios]
        extension_levels = [{'ratio': x, 'price': swing_high - span*(x-1)} for x in extensions]
    return {'side': side, 'swing_low': swing_low, 'swing_high': swing_high, 'retracements': retracements, 'extensions': extension_levels}
