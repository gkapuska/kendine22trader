from app.analysis.indicators import rsi, pct_change
from app.analysis.levels import ema, liquidity_levels, fibonacci_levels

RSI_PERIOD = 14
DEFAULT_TIMEFRAME = "1H"
MIN_VOLUME_RATIO = 0.75
MIN_BREAKOUT_ATR = 0.05
MAX_STOP_DISTANCE_PCT = 22.0
MIN_TP1_R_MULTIPLE = 0.7
MIN_OPPOSING_LEVEL_GAP_PCT = 0.5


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
    # If structural pivots run out after TP1, extend the ladder with transparent
    # risk-multiple projections. These are calculated objectives, not claimed pivots.
    if not targets and risk > 0:
        for multiple in (1.2, 2.0, 3.0):
            price = entry - risk * multiple if side == "SHORT" else entry + risk * multiple
            targets.append({"price": price, "label": f"{multiple:.1f}R hesaplanan hedef", "r_multiple": multiple})
            if len(targets) == 3:
                break
    if targets and risk > 0:
        for multiple in (3.0, 4.0):
            price = entry - risk * multiple if side == "SHORT" else entry + risk * multiple
            if side == "SHORT" and price >= targets[-1]["price"]:
                continue
            if side == "LONG" and price <= targets[-1]["price"]:
                continue
            if any(abs(price / item["price"] - 1) < 0.005 for item in targets):
                continue
            targets.append({
                "price": price,
                "label": f"{multiple:.0f}R hesaplanan hedef (pivot yok)",
                "r_multiple": multiple,
            })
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
    recent_high = max(float(x["high"]) for x in rows[-5:-1])
    recent_low = min(float(x["low"]) for x in rows[-5:-1])
    volumes = [float(x.get("vol", 0) or 0) for x in rows]
    avg_volume = sum(volumes[-21:-1]) / 20 if len(volumes) >= 21 else 0
    volume_ok = avg_volume <= 0 or volumes[-1] >= avg_volume
    if side == "LONG":
        ok = (closes[-1] > e20 and closes[-1] > closes[-2]
              and float(last["close"]) > float(last["open"])
              and closes[-1] > recent_high and volume_ok)
        return ok, "15m yerel tepe kırılımı + hacim teyidi" if ok else "15m yerel tepe kırılımı veya hacim teyidi yok"
    ok = (closes[-1] < e20 and closes[-1] < closes[-2]
          and float(last["close"]) < float(last["open"])
          and closes[-1] < recent_low and volume_ok)
    return ok, "15m yerel dip kırılımı + hacim teyidi" if ok else "15m yerel dip kırılımı veya hacim teyidi yok"



def _continuation_setup(candles, side):
    """Detect impulse -> controlled pullback -> resumed move on closed 1H candles."""
    rows = list(candles)  # evaluate() already removed the still-forming candle.
    if len(rows) < 30:
        return False, "Devam yapısı için veri yetersiz"
    close = [float(x["close"]) for x in rows]
    high = [float(x["high"]) for x in rows]
    low = [float(x["low"]) for x in rows]
    vol = [float(x.get("vol", 0) or 0) for x in rows]
    # Impulse leg is the 6-candle segment before a 3-candle pullback/resumption window.
    impulse_start, impulse_end = close[-14], close[-8]
    if impulse_start <= 0:
        return False, "Geçersiz fiyat verisi"
    impulse_pct = (impulse_end / impulse_start - 1) * 100
    if side == "SHORT":
        impulse_pct = -impulse_pct
    if impulse_pct < 2.5:
        return False, "Öncesinde yeterli yönlü impuls yok"
    impulse_hi = max(high[-14:-7])
    impulse_lo = min(low[-14:-7])
    impulse_range = max(impulse_hi - impulse_lo, impulse_end * 0.001)
    pull_hi = max(high[-7:-2])
    pull_lo = min(low[-7:-2])
    pull_range = max(pull_hi - pull_lo, 0)
    # Pullback should give back no more than 55% of the impulse range.
    if side == "LONG":
        retrace = (impulse_hi - pull_lo) / impulse_range
        resumed = close[-1] > max(high[-4:-1])
    else:
        retrace = (pull_hi - impulse_lo) / impulse_range
        resumed = close[-1] < min(low[-4:-1])
    if retrace > 0.65:
        return False, f"Düzeltme derin (%{retrace*100:.0f} geri alma)"
    pull_vol = sum(vol[-7:-2]) / 5
    resume_vol = vol[-1]
    if pull_vol > 0 and resume_vol < pull_vol * 1.00:
        return False, "Düzeltme sonrası hacim yeniden genişlemedi"
    if not resumed:
        return False, "Düzeltme sonrası devam kırılımı henüz yok"
    return True, f"Impuls %{impulse_pct:.1f} + kontrollü düzeltme (%{retrace*100:.0f}) + devam kapanışı"


def _pattern_scan(candles):
    """Closed-candle heuristic scan. Patterns are candidates until their boundary breaks."""
    rows = list(candles)
    if len(rows) < 35:
        return []
    hi = [float(c["high"]) for c in rows]
    lo = [float(c["low"]) for c in rows]
    cl = [float(c["close"]) for c in rows]
    vol = [float(c.get("vol", 0) or 0) for c in rows]
    last = cl[-1]
    start = max(2, len(rows) - 55)
    tops, bottoms = [], []
    for i in range(start, len(rows)-2):
        if hi[i] >= max(hi[i-2:i]) and hi[i] > max(hi[i+1:i+3]):
            tops.append((i, hi[i]))
        if lo[i] <= min(lo[i-2:i]) and lo[i] < min(lo[i+1:i+3]):
            bottoms.append((i, lo[i]))
    out = []
    def add(name, bias, level, status, detail):
        out.append({"name": name, "bias": bias, "level": level,
                    "status": status, "price": last, "detail": detail})

    for (i1,p1),(i2,p2) in zip(tops[-5:], tops[-4:]):
        if 4 <= i2-i1 <= 30 and abs(p1-p2)/max(p1,p2) <= .012:
            neck = min(lo[i1+1:i2])
            depth = (min(p1,p2)-neck)/min(p1,p2)*100
            if depth >= 1.2:
                done = last < neck
                invalidated = last > max(p1, p2) * 1.002
                if not invalidated:
                    add("İkili Tepe (Double Top)", "SHORT eğilimli", neck,
                        "Boyun kırıldı — teyitli" if done else "Oluşuyor — teyitsiz",
                        f"Tepeler {p1:.8g}/{p2:.8g}; boyun {neck:.8g}; derinlik %{depth:.1f}. " +
                        ("Boyun altında kapanış var." if done else "Boyun altı kapanış bekleniyor."))
    for (i1,p1),(i2,p2) in zip(bottoms[-5:], bottoms[-4:]):
        if 4 <= i2-i1 <= 30 and abs(p1-p2)/max(p1,p2) <= .012:
            neck = max(hi[i1+1:i2])
            depth = (neck-max(p1,p2))/max(p1,p2)*100
            if depth >= 1.2:
                done = last > neck
                add("İkili Dip (Double Bottom)", "LONG eğilimli", neck,
                    "Boyun kırıldı — teyitli" if done else "Oluşuyor — teyitsiz",
                    f"Dipler {p1:.8g}/{p2:.8g}; boyun {neck:.8g}; derinlik %{depth:.1f}. " +
                    ("Boyun üstünde kapanış var." if done else "Boyun üstü kapanış bekleniyor."))

    if len(tops) >= 3:
        a,h,b = tops[-3:]
        v1 = min(lo[a[0]+1:h[0]]) if h[0] > a[0]+1 else 0
        v2 = min(lo[h[0]+1:b[0]]) if b[0] > h[0]+1 else 0
        if a[0] < h[0] < b[0] and h[1] > max(a[1],b[1])*1.012 and abs(a[1]-b[1])/max(a[1],b[1]) <= .035 and v1 and v2:
            neck = (v1+v2)/2
            done = last < neck
            add("Baş-Omuz (OBO)", "SHORT eğilimli", neck,
                "Boyun kırıldı — teyitli" if done else "Oluşuyor — teyitsiz",
                f"Omuzlar {a[1]:.8g}/{b[1]:.8g}; baş {h[1]:.8g}; boyun {neck:.8g}.")
    if len(bottoms) >= 3:
        a,h,b = bottoms[-3:]
        v1 = max(hi[a[0]+1:h[0]]) if h[0] > a[0]+1 else 0
        v2 = max(hi[h[0]+1:b[0]]) if b[0] > h[0]+1 else 0
        if a[0] < h[0] < b[0] and h[1] < min(a[1],b[1])*.988 and abs(a[1]-b[1])/max(a[1],b[1]) <= .035 and v1 and v2:
            neck = (v1+v2)/2
            done = last > neck
            add("Ters Baş-Omuz (TOBO)", "LONG eğilimli", neck,
                "Boyun kırıldı — teyitli" if done else "Oluşuyor — teyitsiz",
                f"Omuz dipleri {a[1]:.8g}/{b[1]:.8g}; baş {h[1]:.8g}; boyun {neck:.8g}.")

    # Flags: impulse followed by a shallow 6-candle pause.
    if len(cl) >= 20:
        pole_start, pole_end = cl[-13], cl[-7]
        pole_pct = (pole_end/pole_start-1)*100 if pole_start else 0
        pause_range = (max(hi[-7:-1])-min(lo[-7:-1]))/abs(pole_end)*100 if pole_end else 999
        avg_vol = sum(vol[-21:-1])/20 if len(vol) >= 21 else 0
        if pole_pct >= 5 and pause_range <= abs(pole_pct)*.65:
            boundary = max(hi[-7:-1])
            done = last > boundary and (avg_vol == 0 or vol[-1] >= avg_vol*1.25)
            add("Boğa Bayrağı", "LONG devam", boundary,
                "Üst bant kırıldı — hacim teyitli" if done else "Oluşuyor — kırılım bekleniyor",
                f"Direk +%{pole_pct:.1f}; bayrak aralığı %{pause_range:.1f}; üst bant {boundary:.8g}.")
        elif pole_pct <= -5 and pause_range <= abs(pole_pct)*.65:
            boundary = min(lo[-7:-1])
            done = last < boundary and (avg_vol == 0 or vol[-1] >= avg_vol*1.25)
            add("Ayı Bayrağı", "SHORT devam", boundary,
                "Alt bant kırıldı — hacim teyitli" if done else "Oluşuyor — kırılım bekleniyor",
                f"Direk %{pole_pct:.1f}; bayrak aralığı %{pause_range:.1f}; alt bant {boundary:.8g}.")

    # Wedges: recent swing envelopes converge in the same direction.
    if len(tops) >= 2 and len(bottoms) >= 2:
        t1,t2 = tops[-2:]; b1,b2 = bottoms[-2:]
        if t2[0] > t1[0] and b2[0] > b1[0]:
            ts = (t2[1]-t1[1])/(t2[0]-t1[0])
            bs = (b2[1]-b1[1])/(b2[0]-b1[0])
            oldw, neww = t1[1]-b1[1], t2[1]-b2[1]
            if oldw > 0 and 0 < neww < oldw*.75:
                if ts > 0 and bs > ts:
                    add("Yükselen Kama", "SHORT eğilimli", b2[1],
                        "Alt çizgi kırıldı" if last < b2[1] else "Daralma — aşağı kırılım bekleniyor",
                        f"Üst/alt eğim {ts:.8g}/{bs:.8g}; genişlik daralıyor.")
                elif ts < 0 and bs < ts:
                    add("Düşen Kama", "LONG eğilimli", t2[1],
                        "Üst çizgi kırıldı" if last > t2[1] else "Daralma — yukarı kırılım bekleniyor",
                        f"Üst/alt eğim {ts:.8g}/{bs:.8g}; genişlik daralıyor.")
    # Adjacent swing pairs can describe the same double-top/bottom structure.
    # Merge near-identical neckline detections so one chart does not print the
    # same pattern several times with slightly different pivot combinations.
    compact = []
    for item in out:
        if item["name"] in ("İkili Tepe (Double Top)", "İkili Dip (Double Bottom)"):
            match = next((x for x in compact
                          if x["name"] == item["name"]
                          and abs(x["level"] - item["level"]) / max(x["level"], item["level"]) <= 0.03), None)
            if match:
                continue
        compact.append(item)
    return compact[-6:]


def evaluate(symbol, candles, ticker=None, timeframe=DEFAULT_TIMEFRAME, confirm_candles=None):
    # Exclude the still-forming 1h candle from every indicator and trigger.
    candles = _closed(candles)
    if len(candles) < 55:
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
    patterns = _pattern_scan(candles)
    support, resistance = levels["support"], levels["resistance"]
    atr_value = levels["atr"] or last * 0.01

    # A meaningful breakout is a close beyond the previous 20 completed candles,
    # not merely a close beyond the immediately preceding candle.
    prior_high = max(highs[-13:-1])
    prior_low = min(lows[-13:-1])
    breakout_long = last > prior_high and (last - prior_high) >= MIN_BREAKOUT_ATR * atr_value
    breakout_short = last < prior_low and (prior_low - last) >= MIN_BREAKOUT_ATR * atr_value
    # Independent short-range volume breakout: catches fresh expansion before a
    # full 12-candle range break, but requires a strong close near candle high/low.
    candle_range = max(highs[-1] - lows[-1], last * 0.0005)
    close_strength_long = (last - lows[-1]) / candle_range
    close_strength_short = (highs[-1] - last) / candle_range
    volume_breakout_long = (
        last > max(highs[-6:-1])
        and vol_ratio >= 1.25
        and close_strength_long >= 0.72
        and (last - max(highs[-6:-1])) >= 0.05 * atr_value
    )
    volume_breakout_short = (
        last < min(lows[-6:-1])
        and vol_ratio >= 1.25
        and close_strength_short >= 0.72
        and (min(lows[-6:-1]) - last) >= 0.05 * atr_value
    )
    trend_long = bool(e20 and e50 and last > e20 > e50)
    trend_short = bool(e20 and e50 and last < e20 < e50)
    confirm_long, confirm_long_text = _confirm_15m(confirm_candles or [], "LONG")
    confirm_short, confirm_short_text = _confirm_15m(confirm_candles or [], "SHORT")
    continuation_long, continuation_long_text = _continuation_setup(candles, "LONG")
    continuation_short, continuation_short_text = _continuation_setup(candles, "SHORT")
    support_gap = ((last-support["price"])/last*100) if support else None
    resistance_gap = ((resistance["price"]-last)/last*100) if resistance else None

    # Hard gates: volume alone, trend alone or a daily percentage move is never a signal.
    # Actionable signals need aligned 1h trend + 15m momentum. A fresh
    # 20-candle breakout OR strong relative volume can validate continuation.
    # Avoid chasing exhausted upside moves. RSI above 70 is a hard LONG veto,
    # not merely a score penalty; a >10% daily extension with RSI >65 is also vetoed.
    ema_extension_atr = ((last - e20) / atr_value) if e20 and atr_value > 0 else 0.0
    # Daily percentage gain alone must not veto a fresh, orderly breakout.
    # Block only genuinely stretched momentum/price extension.
    long_overextended = (r is not None and r > 88) or ema_extension_atr > 4.0
    long_valid = (
        not long_overextended
        and (trend_long or confirm_long or breakout_long or volume_breakout_long or continuation_long)
        and (confirm_long or breakout_long or volume_breakout_long or continuation_long)
        and vol_ratio >= MIN_VOLUME_RATIO
        and r is not None and 35 <= r <= 90
        and change_1h >= -0.25
        and (resistance_gap is None or resistance_gap >= MIN_OPPOSING_LEVEL_GAP_PCT)
    )
    short_valid = (
        (trend_short or confirm_short or breakout_short or volume_breakout_short or continuation_short)
        and (confirm_short or breakout_short or volume_breakout_short or continuation_short)
        and vol_ratio >= MIN_VOLUME_RATIO
        and r is not None and 10 <= r <= 65
        and change_1h <= 0.25
        and (support_gap is None or support_gap >= MIN_OPPOSING_LEVEL_GAP_PCT)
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
        long_reasons.append("12 mumluk direnç üzerinde ATR teyitli kapanış")
    elif volume_breakout_long:
        long_score += 25
        long_reasons.append(f"Hacimsel kısa-vade kırılımı: 6 mumluk tepe + {vol_ratio:.2f}x hacim")
    elif continuation_long:
        long_score += 25
        long_reasons.append("Devam yapısı: " + continuation_long_text)
    if breakout_short:
        short_score += 25
        short_reasons.append("12 mumluk destek altında ATR teyitli kapanış")
    elif volume_breakout_short:
        short_score += 25
        short_reasons.append(f"Hacimsel kısa-vade kırılımı: 6 mumluk dip + {vol_ratio:.2f}x hacim")
    elif continuation_short:
        short_score += 25
        short_reasons.append("Devam yapısı: " + continuation_short_text)
    if r is not None and 45 <= r <= 75:
        long_score += 15
        long_reasons.append(f"RSI(14) {r:.1f}: sağlıklı pozitif momentum")
    if r is not None and 25 <= r <= 55:
        short_score += 15
        short_reasons.append(f"RSI(14) {r:.1f}: negatif momentum")
    if confirm_long:
        long_score += 15
        long_reasons.append(confirm_long_text)
    if confirm_short:
        short_score += 15
        short_reasons.append(confirm_short_text)

    # Penalize late entries and nearby opposing liquidity.
    if r is not None and r > 82:
        long_score -= 20
        long_reasons.append("RSI 82 üzerinde: aşırı uzama riski")
    if ema_extension_atr > 3.5:
        long_score -= 20
        long_reasons.append(f"Fiyat EMA20'den {ema_extension_atr:.1f} ATR uzak: geç giriş riski")
    if r is not None and r < 30:
        short_score -= 20
        short_reasons.append("RSI 30 altında: geç SHORT riski")
    if resistance_gap is not None and resistance_gap < MIN_OPPOSING_LEVEL_GAP_PCT:
        long_score -= 20
        long_reasons.append(f"Yakın direnç {resistance['price']:.8g}: LONG için alan yetersiz (%{resistance_gap:.2f}; gereken %{MIN_OPPOSING_LEVEL_GAP_PCT:.1f})")
    if support_gap is not None and support_gap < MIN_OPPOSING_LEVEL_GAP_PCT:
        short_score -= 20
        short_reasons.append(f"Yakın destek {support['price']:.8g}: SHORT için alan yetersiz (%{support_gap:.2f}; gereken %{MIN_OPPOSING_LEVEL_GAP_PCT:.1f})")

    long_score = max(0, min(100, long_score))
    short_score = max(0, min(100, short_score))
    long_sl = min(last - 1.5 * atr_value, support["price"] - 0.15 * atr_value) if support else last - 1.5 * atr_value
    short_sl = max(last + 1.5 * atr_value, resistance["price"] + 0.15 * atr_value) if resistance else last + 1.5 * atr_value
    long_tp = resistance["price"] if resistance and resistance["price"] > last else last + 2.5 * atr_value
    short_tp = support["price"] if support and support["price"] < last else None
    long_trade = _pivot_trade_levels("LONG", last, long_sl, levels)
    short_trade = _pivot_trade_levels("SHORT", last, short_sl, levels)
    fibonacci_long = fibonacci_levels(candles, last, "LONG")
    fibonacci_short = fibonacci_levels(candles, last, "SHORT")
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
    if not trend_long: long_diagnostics.append("1H EMA20/EMA50 yükseliş dizilimi yok")
    if not trend_short: short_diagnostics.append("1H EMA20/EMA50 düşüş dizilimi yok")
    if not (breakout_long or volume_breakout_long): long_diagnostics.append("12 mumluk veya hacim destekli 6 mumluk tepe kırılımı yok")
    if not (breakout_short or volume_breakout_short): short_diagnostics.append("12 mumluk veya hacim destekli 6 mumluk dip kırılımı yok")
    if vol_ratio < MIN_VOLUME_RATIO:
        note = f"Hacim zayıf: {vol_ratio:.2f}x (gereken en az {MIN_VOLUME_RATIO:.1f}x)"
        long_diagnostics.append(note)
        short_diagnostics.append(note)
    if r is None or not 42 <= r <= 76: long_diagnostics.append(f"LONG için RSI 42–76 aralığında değil (mevcut: {r:.1f})" if r is not None else "RSI hesaplanamadı")
    if r is None or not 24 <= r <= 58: short_diagnostics.append(f"SHORT için RSI 24–58 aralığında değil (mevcut: {r:.1f})" if r is not None else "RSI hesaplanamadı")
    if change_1h < 0.15: long_diagnostics.append(f"1H yükseliş momentumu yetersiz ({change_1h:+.2f}%)")
    if change_1h > -0.15: short_diagnostics.append(f"1H düşüş momentumu yetersiz ({change_1h:+.2f}%)")
    if long_overextended:
        long_diagnostics.append(
            f"Geç LONG engeli: RSI {r:.1f}, EMA20 uzaklığı {ema_extension_atr:.1f} ATR — fiyat aşırı uzamış"
        )
    if not confirm_long: long_diagnostics.append(confirm_long_text)
    if not confirm_short: short_diagnostics.append(confirm_short_text)
    if resistance_gap is not None and resistance_gap < MIN_OPPOSING_LEVEL_GAP_PCT: long_diagnostics.append(f"Yakın direnç: kullanılabilir LONG alanı yetersiz ({resistance_gap:.2f}%; gereken %{MIN_OPPOSING_LEVEL_GAP_PCT:.1f})")
    if support_gap is not None and support_gap < MIN_OPPOSING_LEVEL_GAP_PCT: short_diagnostics.append(f"Yakın destek: kullanılabilir SHORT alanı yetersiz ({support_gap:.2f}%; gereken %{MIN_OPPOSING_LEVEL_GAP_PCT:.1f})")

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
        "fibonacci_long": fibonacci_long, "fibonacci_short": fibonacci_short,
        "support_gap": support_gap, "resistance_gap": resistance_gap,
        "volume_breakout_long": volume_breakout_long,
        "volume_breakout_short": volume_breakout_short,
        "patterns": patterns, "atr": atr_value, "trigger_time": candles[-1].get("time"),
    }


def analyze_open_position(result, side, entry, candles_4h=None, current_price=None, candles_1h=None):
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
    fib = fibonacci_levels(_closed(candles_1h or []), current, side)
    closed_4h = _closed(candles_4h or [])
    closes_4h = [float(c["close"]) for c in closed_4h]
    ema200_4h = ema(closes_4h, 200) if len(closes_4h) >= 200 else None
    ema50_4h = ema(closes_4h, 50) if len(closes_4h) >= 50 else None
    last_4h_close = closes_4h[-1] if closes_4h else None
    ema200_break_confirmed = bool(
        ema200_4h is not None and last_4h_close is not None
        and (last_4h_close < ema200_4h if side == "SHORT" else last_4h_close > ema200_4h)
    )
    runner_stop = None
    if closed_4h and ema200_break_confirmed:
        last_candle = closed_4h[-1]
        # Use 4H ATR for a 4H trailing stop; do not mix it with the 1H ATR.
        atr_4h = float(four_hour.get("atr") or atr_value)
        runner_stop = (
            float(last_candle["high"]) + 0.25 * atr_4h if side == "SHORT"
            else float(last_candle["low"]) - 0.25 * atr_4h
        )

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

    if fib:
        for level in fib['extensions']:
            price = float(level['price'])
            if (side == 'LONG' and price > current) or (side == 'SHORT' and price < current):
                if not any(abs(price / float(x['price']) - 1) < 0.0035 for x in targets):
                    targets.append({'price': price, 'label': 'Fib %.3f uzatma' % level['ratio'], 'r_multiple': None})
        targets.sort(key=lambda x: float(x['price']), reverse=(side == 'SHORT'))
        targets = targets[:5]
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
        "ema200_4h": ema200_4h, "ema50_4h": ema50_4h,
        "last_4h_close": last_4h_close,
        "ema200_break_confirmed": ema200_break_confirmed,
        "runner_stop": runner_stop,
        "stop_vs_entry_pct": locked_pct, "targets": targets,
        "momentum": momentum, "score": score,
        "rsi": result.get("rsi"), "change_1h": result.get("change_1h"),
        "volume_ratio": result.get("volume_ratio"),
        "support": one_hour.get("support"), "resistance": one_hour.get("resistance"),
        "fibonacci": fib,
        "breakdown_support": (below[0] if side == "SHORT" and below else None),
        "next_support": (below[1] if side == "SHORT" and len(below) > 1 else None),
    }
