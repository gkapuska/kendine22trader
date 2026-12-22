from app.analysis.indicators import rsi, pct_change
from app.analysis.levels import ema, liquidity_levels

RSI_PERIOD = 14
DEFAULT_TIMEFRAME = "1H"
MIN_VOLUME_RATIO = 1.25
MIN_BREAKOUT_ATR = 0.10
MAX_STOP_DISTANCE_PCT = 8.0
MIN_TP1_R_MULTIPLE = 1.5


def _pivot_trade_levels(side, entry, stop, levels):
    """Build structural TP ladder from confirmed pivots; never invent support in a price void."""
    risk = abs(stop - entry)
    risk_pct = (risk / entry * 100) if entry > 0 else 999.0
    candidates = levels.get("levels_below" if side == "SHORT" else "levels_above", [])
    ordered = sorted((x for x in candidates if x.get("price", 0) > 0),
                     key=lambda x: x["price"], reverse=(side == "SHORT"))
    targets = []
    for level in ordered:
        price = float(level["price"])
        reward = (entry - price) if side == "SHORT" else (price - entry)
        if reward <= 0 or (risk > 0 and reward / risk < MIN_TP1_R_MULTIPLE):
            continue
        if targets and abs(price / targets[-1]["price"] - 1) < 0.005:
            continue
        targets.append({"price": price, "label": level.get("label", "Pivot"),
                        "r_multiple": reward / risk if risk else 0})
        if len(targets) == 3:
            break
    return {"risk_pct": risk_pct, "targets": targets}


def _closed(candles):
    return candles[:-1] if candles else []


def _confirm_15m(candles, side):
    """Require the latest closed 15m candle to agree with the 1h setup."""
    rows = _closed(candles)
    if len(rows) < 25:
        return False, "15m teyit verisi yetersiz"
    closes = [float(x["close"]) for x in rows]
    e20 = ema(closes, 20)
    last = rows[-1]
    previous = rows[-2]
    if side == "LONG":
        ok = closes[-1] > e20 and closes[-1] > closes[-2] and float(last["close"]) > float(last["open"])
        return ok, "15m pozitif momentum teyidi" if ok else "15m yükseliş teyidi yok"
    ok = closes[-1] < e20 and closes[-1] < closes[-2] and float(last["close"]) < float(last["open"])
    return ok, "15m negatif momentum teyidi" if ok else "15m düşüş teyidi yok"



def _double_top_risk(candles):
    """Block LONG while a confirmed 15m double-top structure remains unresolved."""
    rows = _closed(candles)
    if len(rows) < 15:
        return False, None
    start = max(2, len(rows) - 36)
    peaks = []
    for i in range(start, len(rows) - 2):
        high = float(rows[i]["high"])
        if (high >= float(rows[i-1]["high"]) and high >= float(rows[i-2]["high"])
                and high > float(rows[i+1]["high"]) and high > float(rows[i+2]["high"])):
            peaks.append((i, high))
    # Check the most recent meaningful pair; peaks must be separated by a visible reaction.
    for a in range(len(peaks) - 1, 0, -1):
        i2, h2 = peaks[a]
        for b in range(a - 1, -1, -1):
            i1, h1 = peaks[b]
            distance = i2 - i1
            if distance < 4 or distance > 24:
                continue
            if abs(h1 - h2) / max(h1, h2) > 0.008:
                continue
            neckline = min(float(x["low"]) for x in rows[i1+1:i2])
            depth = (min(h1, h2) - neckline) / min(h1, h2) * 100
            if depth < 1.0:
                continue
            current = float(rows[-1]["close"])
            # Pattern remains active until a 15m close clears both tops by 0.2%.
            if current <= max(h1, h2) * 1.002:
                return True, {"top": max(h1, h2), "neckline": neckline, "depth_pct": depth}
            break
    return False, None

def evaluate(symbol, candles, ticker=None, timeframe=DEFAULT_TIMEFRAME, confirm_candles=None):
    # Exclude the still-forming 1h candle from every indicator and trigger.
    candles = _closed(candles)
    if len(candles) < 105:
        return None
    closes = [float(c["close"]) for c in candles]
    highs = [float(c["high"]) for c in candles]
    lows = [float(c["low"]) for c in candles]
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
    atr_value = levels["atr"] or last * 0.01

    # A meaningful breakout is a close beyond the previous 20 completed candles,
    # not merely a close beyond the immediately preceding candle.
    prior_high = max(highs[-21:-1])
    prior_low = min(lows[-21:-1])
    breakout_long = last > prior_high and (last - prior_high) >= MIN_BREAKOUT_ATR * atr_value
    breakout_short = last < prior_low and (prior_low - last) >= MIN_BREAKOUT_ATR * atr_value
    trend_long = bool(e20 and e50 and e100 and last > e20 > e50 > e100)
    trend_short = bool(e20 and e50 and e100 and last < e20 < e50 < e100)
    confirm_long, confirm_long_text = _confirm_15m(confirm_candles or [], "LONG")
    confirm_short, confirm_short_text = _confirm_15m(confirm_candles or [], "SHORT")
    double_top, double_top_levels = _double_top_risk(confirm_candles or [])
    if double_top:
        confirm_long = False
        confirm_long_text = (
            f"15m ikili tepe riski: tepe {double_top_levels['top']:.8g}, "
            f"boyun çizgisi {double_top_levels['neckline']:.8g}; tepe üstü kapanış bekleniyor"
        )

    support_gap = ((last-support["price"])/last*100) if support else None
    resistance_gap = ((resistance["price"]-last)/last*100) if resistance else None

    # Hard gates: volume alone, trend alone or a daily percentage move is never a signal.
    # Actionable signals need aligned 1h trend + 15m momentum. A fresh
    # 20-candle breakout OR strong relative volume can validate continuation.
    long_valid = (
        not double_top
        and trend_long and confirm_long
        and (breakout_long or vol_ratio >= 1.8)
        and vol_ratio >= MIN_VOLUME_RATIO
        and r is not None and 48 <= r <= 72
        and change_1h >= 0.15
        and (resistance_gap is None or resistance_gap >= 0.5)
    )
    short_valid = (
        trend_short and confirm_short
        and (breakout_short or vol_ratio >= 1.8)
        and vol_ratio >= MIN_VOLUME_RATIO
        and r is not None and 28 <= r <= 52
        and change_1h <= -0.15
        and (support_gap is None or support_gap >= 0.5)
    )

    long_score = 0
    short_score = 0
    long_reasons = []
    short_reasons = []
    if trend_long:
        long_score += 25
        long_reasons.append("EMA20 > EMA50 > EMA100 ve fiyat EMA20 üzerinde")
    if trend_short:
        short_score += 25
        short_reasons.append("EMA20 < EMA50 < EMA100 ve fiyat EMA20 altında")
    if vol_ratio >= MIN_VOLUME_RATIO:
        if change_1h > 0:
            long_score += 20
            long_reasons.append(f"Yükseliş hacmi 20 mum ortalamasının {vol_ratio:.2f} katı")
        elif change_1h < 0:
            short_score += 20
            short_reasons.append(f"Düşüş hacmi 20 mum ortalamasının {vol_ratio:.2f} katı")
    if breakout_long:
        long_score += 25
        long_reasons.append("20 mumluk direnç üzerinde ATR teyitli kapanış")
    if breakout_short:
        short_score += 25
        short_reasons.append("20 mumluk destek altında ATR teyitli kapanış")
    if r is not None and 50 <= r <= 70:
        long_score += 15
        long_reasons.append(f"RSI(14) {r:.1f}: sağlıklı pozitif momentum")
    if r is not None and 30 <= r <= 50:
        short_score += 15
        short_reasons.append(f"RSI(14) {r:.1f}: negatif momentum")
    if confirm_long:
        long_score += 15
        long_reasons.append(confirm_long_text)
    if confirm_short:
        short_score += 15
        short_reasons.append(confirm_short_text)

    # Penalize late entries and nearby opposing liquidity.
    if r is not None and r > 70:
        long_score -= 20
        long_reasons.append("RSI 70 üzerinde: geç LONG riski")
    if r is not None and r < 30:
        short_score -= 20
        short_reasons.append("RSI 30 altında: geç SHORT riski")
    if resistance_gap is not None and resistance_gap < 0.8:
        long_score -= 20
        long_reasons.append(f"Yakın direnç {resistance['price']:.8g}: LONG alanı dar")
    if support_gap is not None and support_gap < 0.8:
        short_score -= 20
        short_reasons.append(f"Yakın destek {support['price']:.8g}: SHORT alanı dar")

    long_score = max(0, min(100, long_score))
    short_score = max(0, min(100, short_score))
    long_sl = min(last - 1.5 * atr_value, support["price"] - 0.15 * atr_value) if support else last - 1.5 * atr_value
    short_sl = max(last + 1.5 * atr_value, resistance["price"] + 0.15 * atr_value) if resistance else last + 1.5 * atr_value
    long_tp = resistance["price"] if resistance and resistance["price"] > last else last + 2.5 * atr_value
    short_tp = support["price"] if support and support["price"] < last else None
    long_trade = _pivot_trade_levels("LONG", last, long_sl, levels)
    short_trade = _pivot_trade_levels("SHORT", last, short_sl, levels)
    long_valid = long_valid and long_trade["risk_pct"] <= MAX_STOP_DISTANCE_PCT and bool(long_trade["targets"])
    short_valid = short_valid and short_trade["risk_pct"] <= MAX_STOP_DISTANCE_PCT and bool(short_trade["targets"])
    long_diagnostic_risk = (f"Stop mesafesi çok geniş: %{long_trade['risk_pct']:.1f} (üst sınır %{MAX_STOP_DISTANCE_PCT:.0f})"
                            if long_trade["risk_pct"] > MAX_STOP_DISTANCE_PCT else "")
    short_diagnostic_risk = (f"Stop mesafesi çok geniş: %{short_trade['risk_pct']:.1f} (üst sınır %{MAX_STOP_DISTANCE_PCT:.0f})"
                             if short_trade["risk_pct"] > MAX_STOP_DISTANCE_PCT else "")
    long_diagnostic_target = (f"Yeterli risk/getiri oranına sahip pivot TP1 bulunamadı (en az {MIN_TP1_R_MULTIPLE:.1f}R)"
                              if not long_trade["targets"] else "")
    short_diagnostic_target = (f"Yeterli risk/getiri oranına sahip pivot TP1 bulunamadı (en az {MIN_TP1_R_MULTIPLE:.1f}R)"
                               if not short_trade["targets"] else "")

    # Explain every missing gate; a zero signal score must never look like an empty analysis.
    long_diagnostics = []
    short_diagnostics = []
    if long_diagnostic_risk: long_diagnostics.append(long_diagnostic_risk)
    if short_diagnostic_risk: short_diagnostics.append(short_diagnostic_risk)
    if long_diagnostic_target: long_diagnostics.append(long_diagnostic_target)
    if short_diagnostic_target: short_diagnostics.append(short_diagnostic_target)
    if not trend_long: long_diagnostics.append("1H EMA trendi tam yükseliş diziliminde değil")
    if not trend_short: short_diagnostics.append("1H EMA trendi tam düşüş diziliminde değil")
    if not breakout_long: long_diagnostics.append("Son 20 mumun tepesinin üzerinde ATR teyitli kırılım yok")
    if not breakout_short: short_diagnostics.append("Son 20 mumun dibinin altında ATR teyitli kırılım yok")
    if vol_ratio < MIN_VOLUME_RATIO:
        note = f"Hacim zayıf: {vol_ratio:.2f}x (gereken en az {MIN_VOLUME_RATIO:.1f}x)"
        long_diagnostics.append(note)
        short_diagnostics.append(note)
    if r is None or not 48 <= r <= 72: long_diagnostics.append(f"LONG için RSI 48–72 aralığında değil (mevcut: {r:.1f})" if r is not None else "RSI hesaplanamadı")
    if r is None or not 28 <= r <= 52: short_diagnostics.append(f"SHORT için RSI 28–52 aralığında değil (mevcut: {r:.1f})" if r is not None else "RSI hesaplanamadı")
    if change_1h < 0.15: long_diagnostics.append(f"1H yükseliş momentumu yetersiz ({change_1h:+.2f}%)")
    if change_1h > -0.15: short_diagnostics.append(f"1H düşüş momentumu yetersiz ({change_1h:+.2f}%)")
    if not confirm_long: long_diagnostics.append(confirm_long_text)
    if not confirm_short: short_diagnostics.append(confirm_short_text)
    if resistance_gap is not None and resistance_gap < 0.8: long_diagnostics.append(f"Yakın direnç alanı dar ({resistance_gap:.2f}%)")
    if support_gap is not None and support_gap < 0.8: short_diagnostics.append(f"Yakın destek alanı dar ({support_gap:.2f}%)")

    return {
        "symbol": symbol, "price": last, "rsi": r,
        "rsi_period": RSI_PERIOD, "timeframe": timeframe,
        "volume_ratio": vol_ratio, "change_1h": change_1h,
        "change_24h": change_24h, "long_score": long_score,
        "short_score": short_score, "long_valid": long_valid,
        "short_valid": short_valid, "long_reasons": long_reasons,
        "short_reasons": short_reasons, "long_diagnostics": long_diagnostics,
        "short_diagnostics": short_diagnostics, "levels": levels,
        "long_entry": last, "short_entry": last,
        "long_sl": long_sl, "short_sl": short_sl,
        "long_tp": long_tp, "short_tp": short_tp,
        "long_trade": long_trade, "short_trade": short_trade,
        "support_gap": support_gap, "resistance_gap": resistance_gap,
        "atr": atr_value, "trigger_time": candles[-1].get("time"),
    }


def analyze_open_position(result, side, entry, candles_4h=None, current_price=None):
    """Analyze an already-open position from its entry and current market structure."""
    side = side.upper()
    if side not in ("LONG", "SHORT") or entry <= 0:
        raise ValueError("Yön LONG/SHORT ve giriş fiyatı pozitif olmalı.")

    current = float(current_price or result["price"])
    one_hour = result["levels"]
    four_hour = liquidity_levels(_closed(candles_4h or []), current) if candles_4h else {
        "levels_below": [], "levels_above": [], "support": None, "resistance": None
    }
    below = list(one_hour.get("levels_below", [])) + [dict(x, label="4H " + x.get("label", "pivot")) for x in four_hour.get("levels_below", [])]
    above = list(one_hour.get("levels_above", [])) + [dict(x, label="4H " + x.get("label", "pivot")) for x in four_hour.get("levels_above", [])]

    def unique_levels(items, descending=False):
        items = sorted((dict(x) for x in items if float(x.get("price", 0)) > 0),
                       key=lambda x: float(x["price"]), reverse=descending)
        out = []
        for item in items:
            if not out or abs(float(item["price"]) / float(out[-1]["price"]) - 1) > 0.0035:
                out.append(item)
            elif "4H" not in out[-1].get("label", "") and "4H" in item.get("label", ""):
                out[-1] = item
        return out

    below = unique_levels([dict(x, label=x.get("label", "1H")) for x in below], descending=True)
    above = unique_levels([dict(x, label=x.get("label", "1H")) for x in above])
    atr_value = float(result.get("atr") or current * 0.01)

    if side == "SHORT":
        opposing = next((x for x in above if float(x["price"]) > current), None)
        structural_stop = max(current + 1.5 * atr_value,
                              float(opposing["price"]) + 0.15 * atr_value if opposing else 0)
        target_levels = [x for x in below if float(x["price"]) < current]
        pnl_pct = (entry - current) / entry * 100
        locked_pct = (entry - structural_stop) / entry * 100
        score = result["short_score"]
        weakening = result["change_1h"] > 0.15 or (result["rsi"] is not None and result["rsi"] > 55)
    else:
        opposing = next((x for x in below if float(x["price"]) < current), None)
        structural_stop = min(current - 1.5 * atr_value,
                              float(opposing["price"]) - 0.15 * atr_value if opposing else current - 1.5 * atr_value)
        target_levels = [x for x in above if float(x["price"]) > current]
        pnl_pct = (current - entry) / entry * 100
        locked_pct = (structural_stop - entry) / entry * 100
        score = result["long_score"]
        weakening = result["change_1h"] < -0.15 or (result["rsi"] is not None and result["rsi"] < 45)

    targets = []
    for level in target_levels:
        price = float(level["price"])
        if side == "SHORT" and price >= current:
            continue
        if side == "LONG" and price <= current:
            continue
        reward = entry - price if side == "SHORT" else price - entry
        if reward <= 0:
            continue
        risk = abs(structural_stop - entry)
        targets.append({"price": price, "label": level.get("label", "Pivot"),
                        "r_multiple": reward / risk if risk else None})
        if len(targets) == 3:
            break

    if weakening:
        momentum = "⚠️ Zayıflama işareti var"
    elif score >= 70:
        momentum = "✅ Yön momentumu güçlü"
    elif score >= 45:
        momentum = "🟡 Yön momentumu orta"
    else:
        momentum = "⛔ Yön momentumu zayıf"

    return {
        "side": side, "entry": float(entry), "current": current,
        "pnl_pct": pnl_pct, "stop": structural_stop,
        "stop_vs_entry_pct": locked_pct, "targets": targets,
        "momentum": momentum, "score": score,
        "rsi": result.get("rsi"), "change_1h": result.get("change_1h"),
        "volume_ratio": result.get("volume_ratio"),
        "support": one_hour.get("support"), "resistance": one_hour.get("resistance"),
        "breakdown_support": (below[0] if side == "SHORT" and below else None),
        "next_support": (below[1] if side == "SHORT" and len(below) > 1 else None),
    }
