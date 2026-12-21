from app.analysis.indicators import rsi, pct_change
from app.analysis.levels import ema, liquidity_levels

RSI_PERIOD = 14
DEFAULT_TIMEFRAME = "1H"


def evaluate(symbol, candles, ticker, timeframe=DEFAULT_TIMEFRAME):
    # The final candle may still be forming; never score it.
    candles = candles[:-1]
    if len(candles) < 105:
        return None
    closes = [float(c["close"]) for c in candles]
    vols = [float(c["vol"]) for c in candles]
    last = closes[-1]
    change_1h = pct_change(closes[-2], last)
    change_24h = pct_change(closes[-25], last)
    vol_avg = sum(vols[-21:-1]) / 20
    vol_ratio = vols[-1] / vol_avg if vol_avg else 0
    r = rsi(closes, RSI_PERIOD)
    e20, e50, e100 = ema(closes, 20), ema(closes, 50), ema(closes, 100)
    levels = liquidity_levels(candles, last)
    support, resistance = levels["support"], levels["resistance"]

    long_score, short_score = 0, 0
    long_reasons, short_reasons = [], []
    if e20 and e50 and e100 and last > e20 > e50 > e100:
        long_score += 25
        long_reasons.append("Fiyat EMA20/50/100 üzerinde; yükseliş dizilimi")
    if e20 and e50 and e100 and last < e20 < e50 < e100:
        short_score += 25
        short_reasons.append("Fiyat EMA20/50/100 altında; düşüş dizilimi")
    if change_24h > 1.5:
        long_score += 10
        long_reasons.append(f"24s değişim +{change_24h:.2f}%")
    if change_24h < -1.5:
        short_score += 10
        short_reasons.append(f"24s değişim {change_24h:.2f}%")
    if vol_ratio >= 1.5 and change_1h > 0:
        long_score += 15
        long_reasons.append(f"Yükseliş hacmi 20 mum ortalamasının {vol_ratio:.2f} katı")
    if vol_ratio >= 1.5 and change_1h < 0:
        short_score += 15
        short_reasons.append(f"Düşüş hacmi 20 mum ortalamasının {vol_ratio:.2f} katı")
    if r is not None and 52 <= r <= 68:
        long_score += 15
        long_reasons.append(f"RSI({RSI_PERIOD}) {r:.1f}: pozitif momentum")
    if r is not None and 32 <= r <= 48:
        short_score += 15
        short_reasons.append(f"RSI({RSI_PERIOD}) {r:.1f}: negatif momentum")
    if closes[-1] > candles[-2]["high"]:
        long_score += 20
        long_reasons.append("Tamamlanmış mum önceki mum tepesini kırdı")
    if closes[-1] < candles[-2]["low"]:
        short_score += 20
        short_reasons.append("Tamamlanmış mum önceki mum dibini kırdı")

    atr_value = levels["atr"] or last * 0.01
    support_gap = ((last-support["price"])/last*100) if support else None
    resistance_gap = ((resistance["price"]-last)/last*100) if resistance else None
    # Avoid chasing an exhausted move directly into the next opposing level.
    if r is not None and r < 30:
        short_score -= 20
        short_reasons.append("RSI 30 altında: dipten SHORT kovalamak riskli")
    if r is not None and r > 70:
        long_score -= 20
        long_reasons.append("RSI 70 üzerinde: tepeden LONG kovalamak riskli")
    if support_gap is not None and support_gap < 0.8:
        short_score -= 20
        short_reasons.append(f"Yakın destek {support['price']:.8g} ({support_gap:.2f}%): SHORT alanı dar")
    if resistance_gap is not None and resistance_gap < 0.8:
        long_score -= 20
        long_reasons.append(f"Yakın direnç {resistance['price']:.8g} ({resistance_gap:.2f}%): LONG alanı dar")

    long_score = max(0, min(100, long_score))
    short_score = max(0, min(100, short_score))
    long_entry, short_entry = last, last
    long_sl, short_sl = last - 1.5*atr_value, last + 1.5*atr_value
    long_tp = resistance["price"] if resistance and resistance["price"] > last else last + 2.5*atr_value
    short_tp = support["price"] if support and support["price"] < last else last - 2.5*atr_value

    return {
        "symbol": symbol, "price": last, "rsi": r,
        "rsi_period": RSI_PERIOD, "timeframe": timeframe,
        "volume_ratio": vol_ratio, "change_1h": change_1h,
        "change_24h": change_24h, "long_score": long_score,
        "short_score": short_score, "long_reasons": long_reasons,
        "short_reasons": short_reasons, "levels": levels,
        "long_entry": long_entry, "short_entry": short_entry,
        "long_sl": long_sl, "short_sl": short_sl,
        "long_tp": long_tp, "short_tp": short_tp,
        "support_gap": support_gap, "resistance_gap": resistance_gap,
    }
