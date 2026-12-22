from app.analysis.indicators import rsi

MIN_SCORE = 62


def detect_accumulation(candles):
    """Detect a pre-breakout watchlist setup from completed 1h candles only."""
    rows = candles[:-1] if candles else []
    if len(rows) < 80:
        return None

    recent = rows[-24:]
    closes = [float(x["close"]) for x in rows]
    highs = [float(x["high"]) for x in recent]
    lows = [float(x["low"]) for x in recent]
    vols = [float(x["vol"]) for x in rows]
    last = closes[-1]
    if last <= 0:
        return None

    range_pct = (max(highs) - min(lows)) / last * 100
    drift_pct = abs(closes[-1] / closes[-24] - 1) * 100
    recent_vol = sum(vols[-6:]) / 6
    base_vol = sum(vols[-24:-6]) / 18
    volume_trend = recent_vol / base_vol if base_vol > 0 else 0
    current_rsi = rsi(closes, 14)
    previous_rsi = rsi(closes[:-3], 14)
    support = min(lows)
    support_distance = (last / support - 1) * 100 if support > 0 else 999

    score = 0
    reasons = []
    if range_pct <= 6:
        score += 20
        reasons.append(f"24 saatlik bant dar: %{range_pct:.1f}")
    elif range_pct <= 9:
        score += 12
        reasons.append(f"Volatilite sıkışıyor: %{range_pct:.1f} bant")
    if drift_pct <= 3:
        score += 15
        reasons.append(f"Fiyat yatay kalmış: 24 mumda %{drift_pct:.1f} değişim")
    if volume_trend >= 1.5:
        score += 25
        reasons.append(f"Son 6 saatin ortalama hacmi önceki 18 saate göre {volume_trend:.2f}x")
    elif volume_trend >= 1.15:
        score += 18
        reasons.append(f"Hacim kademeli artıyor: {volume_trend:.2f}x")
    if current_rsi is not None and previous_rsi is not None and 38 <= current_rsi <= 62 and current_rsi > previous_rsi:
        score += 15
        reasons.append(f"RSI toparlanıyor: {previous_rsi:.1f} → {current_rsi:.1f}")
    # Repeated support defense: recent lows cluster near the 24h floor and closes reject it.
    floor = min(lows[-12:])
    tests = sum(1 for x in recent[-12:] if (float(x["low"]) / floor - 1) * 100 <= 0.8)
    if tests >= 2 and last > floor * 1.012:
        score += 15
        reasons.append(f"Destek bölgesi en az {tests} kez test edilmiş, fiyat üstünde tutunuyor")
    if support_distance <= 2.5:
        score += 10
        reasons.append(f"Fiyat 24 saatlik tabana yakın: %{support_distance:.1f}")

    # Avoid relabelling an already vertical move as accumulation.
    if abs(closes[-1] / closes[-7] - 1) * 100 > 8:
        return None
    if score < MIN_SCORE:
        return None

    return {
        "score": min(score, 100),
        "price": last,
        "support": support,
        "range_pct": range_pct,
        "volume_trend": volume_trend,
        "rsi": current_rsi,
        "reasons": reasons,
    }
