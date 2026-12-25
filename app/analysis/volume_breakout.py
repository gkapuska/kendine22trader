"""Conservative port of the uploaded ZIP's 1H volume/channel strategy.

This module consumes normalized candles from the existing exchange adapter. It does
not place orders, and its candle-volume pressure estimate is deliberately NOT called
CVD because OHLCV candles do not reveal aggressor-side trade volume.
"""

from math import isfinite


def _true_range(current, previous_close):
    return max(
        current["high"] - current["low"],
        abs(current["high"] - previous_close),
        abs(current["low"] - previous_close),
    )


def evaluate_volume_breakout(candles, *, volume_multiple=2.5,
                             max_channel_width=0.08, max_risk_pct=8.0):
    """Return a signal dictionary for CLOSED 1H candles, or None.

    Candle schema: time/open/high/low/close/vol. At least 80 closed candles
    are required. The latest candle is compared with the preceding 48-candle
    channel; no look-ahead data is used.
    """
    if len(candles) < 80:
        return None

    required = ("open", "high", "low", "close", "vol")
    rows = []
    for candle in candles:
        try:
            row = {key: float(candle[key]) for key in required}
        except (KeyError, TypeError, ValueError):
            return None
        if (not all(isfinite(v) for v in row.values())
                or row["low"] <= 0 or row["high"] < row["low"]
                or row["vol"] < 0):
            return None
        rows.append(row)

    last = rows[-1]
    channel = rows[-49:-1]
    earlier = rows[:-49]
    if len(channel) != 48 or not earlier:
        return None

    high = max(x["high"] for x in channel)
    low = min(x["low"] for x in channel)
    if low <= 0:
        return None
    width = (high - low) / low
    first_half = sum(x["close"] for x in channel[:24])
    second_half = sum(x["close"] for x in channel[24:])
    drift = abs(second_half / first_half - 1) if first_half else float("inf")
    flat = width <= max_channel_width and drift <= 0.02

    average_volume = sum(x["vol"] for x in channel) / len(channel)
    volume_ratio = last["vol"] / average_volume if average_volume > 0 else 0.0
    true_ranges = [
        _true_range(rows[i], rows[i - 1]["close"])
        for i in range(len(rows) - 14, len(rows))
    ]
    atr = sum(true_ranges) / len(true_ranges) if true_ranges else 0.0
    prior = channel[0]["open"] / earlier[0]["open"] - 1 if earlier[0]["open"] else 0.0

    # This is a candle-location weighted volume proxy, not exchange trade-flow CVD.
    total_volume = sum(x["vol"] for x in channel) or 1.0
    pressure = sum(
        x["vol"] * ((x["close"] - x["low"]) - (x["high"] - x["close"]))
        / ((x["high"] - x["low"]) or 1.0)
        for x in channel
    ) / total_volume

    candle_range = last["high"] - last["low"]
    close_location = (
        (last["close"] - last["low"]) / candle_range
        if candle_range > 0 else 0.5
    )
    body_direction = (
        (last["close"] - last["open"]) / candle_range
        if candle_range > 0 else 0.0
    )

    # Volume alone is not directional confirmation. Require the breakout
    # candle itself to close in the direction of the trade, away from its wick.
    long_breakout = (
        volume_ratio >= volume_multiple
        and last["close"] > high
        and last["close"] > last["open"]
        and close_location >= 0.65
    )
    short_breakout = (
        volume_ratio >= volume_multiple
        and last["close"] < low
        and last["close"] < last["open"]
        and close_location <= 0.35
    )
    side = kind = None
    if long_breakout:
        side = "LONG"
        kind = "KANAL KIRILIMI" if flat else "HACİM KIRILIMI"
    elif short_breakout:
        side = "SHORT"
        kind = "KANAL KIRILIMI" if flat else "HACİM KIRILIMI"

    result = {
        "side": side, "kind": kind, "price": last["close"],
        "channel_high": high, "channel_low": low,
        "channel_width_pct": width * 100, "flat": flat,
        "volume_ratio": volume_ratio, "pressure_proxy": pressure,
        "breakout_close_location_pct": close_location * 100,
        "breakout_body_direction": body_direction,
        "atr": atr, "prior_move_pct": prior * 100,
    }

    # Accumulation/distribution is a watch-only context, never an entry signal.
    if side is None and flat and abs(pressure) >= 0.10:
        result["watch_side"] = "LONG" if pressure > 0 else "SHORT"
        place = "TEPEDE " if prior > 0.10 else "DİPTE " if prior < -0.10 else ""
        result["watch_kind"] = place + (
            "AKÜMÜLASYON" if pressure > 0 else "DAĞITIM"
        )
    else:
        result["watch_side"] = result["watch_kind"] = None

    if side:
        direction = 1 if side == "LONG" else -1
        stop = (high if direction > 0 else low) - direction * 0.5 * atr
        risk = abs(last["close"] - stop)
        risk_pct = risk / last["close"] * 100 if last["close"] > 0 else float("inf")
        if risk <= 0 or risk_pct > max_risk_pct:
            result["side"] = result["kind"] = None
            result["rejected_reason"] = (
                f"Stop mesafesi %{risk_pct:.2f}; üst sınır %{max_risk_pct:.1f}"
            )
            return result
        result.update({
            "entry": last["close"], "stop": stop,
            "tp1": last["close"] + direction * 1.5 * risk,
            "tp2": last["close"] + direction * 3.0 * risk,
            "risk_pct": risk_pct,
        })
    return result
