from app.analysis.indicators import rsi, sma, pct_change

RSI_PERIOD = 14
DEFAULT_TIMEFRAME = "1H"


def evaluate(symbol, candles, ticker, timeframe=DEFAULT_TIMEFRAME):
    # Use completed candles only; last candle may still be forming.
    candles = candles[:-1]
    if len(candles) < 35:
        return None
    closes = [c["close"] for c in candles]
    vols = [c["vol"] for c in candles]
    last = closes[-1]
    change_1h = pct_change(closes[-2], last)
    change_24h = pct_change(closes[-25], last) if len(closes) >= 25 else 0
    vol_avg = sum(vols[-21:-1]) / 20
    vol_ratio = vols[-1] / vol_avg if vol_avg else 0
    r = rsi(closes, RSI_PERIOD)
    ma20, ma50 = sma(closes, 20), sma(closes, 50)
    recent_high = max(c["high"] for c in candles[-24:])
    recent_low = min(c["low"] for c in candles[-24:])
    from_high = pct_change(recent_high, last)
    from_low = pct_change(recent_low, last)

    long_score = 0
    short_score = 0
    long_reasons, short_reasons = [], []

    if ma20 and ma50 and last > ma20 > ma50:
        long_score += 25; long_reasons.append("Fiyat EMA/SMA trend filtresinin üzerinde")
    if change_24h > 2:
        long_score += 15; long_reasons.append(f"24s değişim +{change_24h:.1f}%")
    if vol_ratio >= 1.5:
        long_score += 20; long_reasons.append(f"Hacim ortalamanın {vol_ratio:.1f} katı")
    if r is not None and 50 <= r <= 68:
        long_score += 15; long_reasons.append(f"RSI({RSI_PERIOD}) {r:.1f} [{timeframe}], pozitif momentum")
    if last > candles[-2]["high"]:
        long_score += 25; long_reasons.append("Son kapanış önceki mum tepesini aştı")

    if ma20 and ma50 and last < ma20 < ma50:
        short_score += 25; short_reasons.append("Fiyat trend ortalamalarının altında")
    if change_24h < -2:
        short_score += 15; short_reasons.append(f"24s değişim {change_24h:.1f}%")
    if vol_ratio >= 1.3 and change_1h < 0:
        short_score += 15; short_reasons.append("Düşüş mumunda hacim artışı")
    if r is not None and r < 45:
        short_score += 15; short_reasons.append(f"RSI({RSI_PERIOD}) {r:.1f} [{timeframe}], zayıf momentum")
    if last < candles[-2]["low"]:
        short_score += 30; short_reasons.append("Son kapanış önceki mum dibini kırdı")

    return {
        "symbol": symbol, "price": last, "rsi": r,
        "rsi_period": RSI_PERIOD, "timeframe": timeframe,
        "volume_ratio": vol_ratio, "change_1h": change_1h,
        "change_24h": change_24h,
        "long_score": min(100, long_score), "short_score": min(100, short_score),
        "long_reasons": long_reasons, "short_reasons": short_reasons,
        "high_24": recent_high, "low_24": recent_low,
        "from_high": from_high, "from_low": from_low,
    }
