def rsi(values, period=14):
    """Wilder's standard RSI, initialized from the first period then smoothed."""
    if len(values) < period + 1:
        return None
    deltas = [b - a for a, b in zip(values[:-1], values[1:])]
    gains = [max(delta, 0.0) for delta in deltas]
    losses = [max(-delta, 0.0) for delta in deltas]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for gain, loss in zip(gains[period:], losses[period:]):
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
    if avg_loss == 0:
        return 100.0 if avg_gain else 50.0
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def pct_change(old, new):
    if not old:
        return 0.0
    return (new / old - 1) * 100


def sma(values, period):
    if len(values) < period:
        return None
    return sum(values[-period:]) / period
