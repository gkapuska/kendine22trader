"""Weekly pullback and liquidity-sweep radar for MEXC Futures.

This module deliberately emits WATCH alerts only. A wick or a visible order-book
wall is not, by itself, a short entry or proof of liquidation activity.
"""
import logging
import os
import time
from datetime import datetime, timezone

from app import config
from app.utils.state import allowed_signal

log = logging.getLogger(__name__)

MIN_WEEKLY_RISE_PCT = 18.0
MIN_TURNOVER_USDT = config.MIN_TURNOVER_USDT
MAX_SYMBOLS_PER_CYCLE = 80
ALWAYS_MOVERS_PER_CYCLE = 15
MIN_CORRECTION_PCT = 2.0
MAX_CORRECTION_PCT = 24.0


def _num(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _ema(values, period):
    if len(values) < period:
        return None
    alpha = 2.0 / (period + 1)
    value = sum(values[:period]) / period
    for x in values[period:]:
        value = alpha * x + (1 - alpha) * value
    return value


def analyze_weekly_pullback(candles):
    """Use 42 closed 4h candles (~7 days), with no forming candle."""
    rows = candles[:-1] if candles else []
    if len(rows) < 50:
        return None
    week_rows = rows[-42:]
    closes = [_num(x.get("close")) for x in week_rows]
    highs = [_num(x.get("high")) for x in week_rows]
    lows = [_num(x.get("low")) for x in week_rows]
    volumes = [_num(x.get("vol")) for x in week_rows]
    if min(closes) <= 0 or min(highs) <= 0:
        return None

    weekly_change = (closes[-1] / closes[0] - 1) * 100
    swing_high = max(highs)
    drawdown = (swing_high - closes[-1]) / swing_high * 100 if swing_high else 0
    ema20 = _ema(closes, 20)
    ema50 = _ema([_num(x.get("close")) for x in rows], 50)
    trend_intact = bool(ema20 and closes[-1] > ema20 * 0.96 and closes[-1] > ema50 * 0.94)
    if weekly_change < MIN_WEEKLY_RISE_PCT or not (MIN_CORRECTION_PCT <= drawdown <= MAX_CORRECTION_PCT):
        return None

    # Detect an upper-wick rejection / stop sweep on the latest CLOSED 4h candle.
    last = rows[-1]
    candle_range = max(highs[-1] - lows[-1], closes[-1] * 0.0001)
    upper_wick = highs[-1] - max(_num(last.get("open")), closes[-1])
    wick_ratio = upper_wick / candle_range
    prior_high = max(highs[-13:-1])
    swept_high = highs[-1] > prior_high and closes[-1] < prior_high
    avg_volume = sum(volumes[-21:-1]) / 20 if len(volumes) >= 21 else 0
    volume_ratio = volumes[-1] / avg_volume if avg_volume > 0 else 0
    rejection = swept_high and wick_ratio >= 0.30 and (volume_ratio >= 1.15 or wick_ratio >= 0.48)

    # A short setup needs a later close below the prior 3-candle base.
    breakdown_level = min(lows[-4:-1])
    breakdown = closes[-1] < breakdown_level
    return {
        "weekly_change": weekly_change,
        "drawdown": drawdown,
        "swing_high": swing_high,
        "price": closes[-1],
        "ema20": ema20,
        "trend_intact": trend_intact,
        "upper_wick_pct": wick_ratio * 100,
        "swept_high": swept_high,
        "volume_ratio": volume_ratio,
        "rejection": rejection,
        "breakdown_level": breakdown_level,
        "breakdown": breakdown,
        "candle_time": int(_num(last.get("time"))),
    }



def analyze_intraday_wick(candles):
    """Detect a closed 15m sweep of recent highs and the nearby base break."""
    rows = candles[:-1] if candles else []
    if len(rows) < 20:
        return None
    rows = rows[-20:]
    highs = [_num(x.get("high")) for x in rows]
    lows = [_num(x.get("low")) for x in rows]
    closes = [_num(x.get("close")) for x in rows]
    volumes = [_num(x.get("vol")) for x in rows]
    last = rows[-1]
    candle_range = max(highs[-1] - lows[-1], closes[-1] * 0.0001)
    wick_ratio = (highs[-1] - max(_num(last.get("open")), closes[-1])) / candle_range
    prior_high = max(highs[-13:-1])
    swept_high = highs[-1] > prior_high and closes[-1] < prior_high
    avg_volume = sum(volumes[-20:-1]) / 19 if len(volumes) >= 20 else 0
    volume_ratio = volumes[-1] / avg_volume if avg_volume > 0 else 0
    rejection = swept_high and wick_ratio >= 0.30 and (volume_ratio >= 1.15 or wick_ratio >= 0.48)
    breakdown_level = min(lows[-4:-1])
    return {
        "rejection": rejection,
        "upper_wick_pct": wick_ratio * 100,
        "volume_ratio": volume_ratio,
        "swept_high": swept_high,
        "breakdown": closes[-1] < breakdown_level,
        "breakdown_level": breakdown_level,
    }

def summarize_order_book(book, price, contract_size=None):
    """Summarize a current MEXC snapshot; convert contract counts only with contractSize."""
    if not isinstance(book, dict) or price <= 0:
        return None
    asks, bids = book.get("asks") or [], book.get("bids") or []
    def rows(levels, side):
        out = []
        for item in levels:
            try:
                p, qty = float(item[0]), float(item[1])
                if p <= 0 or qty <= 0:
                    continue
                if abs(p / price - 1) <= 0.025:
                    out.append((p, p * qty))
            except (TypeError, ValueError, IndexError):
                continue
        return out
    ask_rows, bid_rows = rows(asks, "ask"), rows(bids, "bid")
    ask_contracts = sum(x[1] / x[0] for x in ask_rows)
    bid_contracts = sum(x[1] / x[0] for x in bid_rows)
    size_ok = contract_size is not None and _num(contract_size) > 0
    ask_notional = sum(x[1] * _num(contract_size) for x in ask_rows) if size_ok else None
    bid_notional = sum(x[1] * _num(contract_size) for x in bid_rows) if size_ok else None
    wall = max(ask_rows, key=lambda x: x[1]) if ask_rows else None
    wall_notional = wall[1] * _num(contract_size) if wall and size_ok else None
    stamp = int(_num(book.get("timestamp")))
    age_seconds = max(0, (datetime.now(timezone.utc).timestamp() * 1000 - stamp) / 1000) if stamp else None
    return {
        "ask_notional": ask_notional,
        "bid_notional": bid_notional,
        "ask_contracts": ask_contracts,
        "bid_contracts": bid_contracts,
        "sell_buy_ratio": ask_notional / bid_notional if ask_notional is not None and bid_notional else None,
        "sell_wall_price": wall[0] if wall else None,
        "sell_wall_usdt": wall_notional,
        "sell_wall_contracts": wall[1] / wall[0] if wall else None,
        "timestamp": stamp,
        "age_seconds": age_seconds,
    }



_CG_PAIR_CACHE = {}
_CG_PAIR_CACHE_AT = 0
_CG_DISABLED_UNTIL = 0


def _coinglass_liquidation_zones(symbol, current_price):
    """Optional CoinGlass MEXC pair liquidation map; intensities are NOT USD."""
    global _CG_PAIR_CACHE, _CG_PAIR_CACHE_AT, _CG_DISABLED_UNTIL
    api_key = os.getenv("COINGLASS_API_KEY", "").strip()
    if not api_key or time.time() < _CG_DISABLED_UNTIL or current_price <= 0:
        return None
    headers = {"CG-API-KEY": api_key, "accept": "application/json"}
    try:
        import requests
        if not _CG_PAIR_CACHE or time.time() - _CG_PAIR_CACHE_AT > 3600:
            pairs_response = requests.get(
                "https://open-api-v4.coinglass.com/api/futures/supported-exchange-pairs",
                params={"exchange": "MEXC"}, headers=headers, timeout=10,
            )
            pairs_response.raise_for_status()
            pairs_payload = pairs_response.json()
            if str(pairs_payload.get("code")) != "0":
                raise ValueError("CoinGlass supported-pairs response not successful")
            rows = (pairs_payload.get("data") or {}).get("MEXC") or []
            _CG_PAIR_CACHE = {
                str(row.get("base_asset", "")).upper(): row.get("instrument_id")
                for row in rows
                if row.get("quote_asset") == "USDT"
                and row.get("settlement_currency") == "USDT"
                and row.get("instrument_id")
                and not row.get("expiry_time")
            }
            _CG_PAIR_CACHE_AT = time.time()
        base = symbol[:-5].upper() if symbol.endswith("_USDT") else symbol.upper()
        instrument = _CG_PAIR_CACHE.get(base)
        if not instrument:
            return None
        response = requests.get(
            "https://open-api-v4.coinglass.com/api/futures/liquidation/map",
            params={"exchange": "MEXC", "symbol": instrument, "range": "1d"},
            headers=headers, timeout=10,
        )
        response.raise_for_status()
        payload = response.json()
        if str(payload.get("code")) != "0":
            message = str(payload.get("msg") or "CoinGlass liquidation-map permission or data error")
            if "401" in message or "permission" in message.lower() or "plan" in message.lower():
                _CG_DISABLED_UNTIL = time.time() + 3600
            log.warning("CoinGlass likidasyon haritası %s: %s", symbol, message)
            return None
        data = payload.get("data") or {}
        raw_map = data.get("data") or {}
        levels = []
        for level_key, entries in raw_map.items():
            price_level = _num(level_key)
            if price_level <= 0 or not isinstance(entries, list):
                continue
            intensity = 0.0
            for entry in entries:
                if isinstance(entry, (list, tuple)) and len(entry) > 1:
                    intensity += _num(entry[1])
            if intensity > 0:
                levels.append((price_level, intensity))
        above = sorted((x for x in levels if x[0] > current_price), key=lambda x: x[1], reverse=True)[:3]
        below = sorted((x for x in levels if x[0] < current_price), key=lambda x: x[1], reverse=True)[:3]
        return {
            "source": "CoinGlass MEXC model map",
            "last_price": _num(data.get("last_price")),
            "above": above,
            "below": below,
        }
    except Exception as exc:
        log.warning("CoinGlass MEXC likidasyon haritası kullanılamıyor (%s): %s", symbol, exc)
        return None


def format_liquidation_zones(zones):
    if not zones:
        return "CoinGlass haritası yok; yalnızca mumlardan türetilen tahmini stop havuzu kullanılıyor."
    def fmt(items):
        return " · ".join(f"{price:.8g} (yoğunluk {intensity:.1f})" for price, intensity in items) or "veri yok"
    return (
        "CoinGlass MEXC model yoğunluğu — üst: " + fmt(zones["above"])
        + " | alt: " + fmt(zones["below"])
        + " | Yoğunluk USD/likidasyon tutarı değildir."
    )

def run_market_radar(scanner):
    """Scan liquid MEXC contracts for weekly gainers in correction and top wicks."""
    exchange = scanner.exchange
    bot = scanner.bot
    tickers = exchange.tickers()
    eligible = []
    for t in tickers:
        symbol = str(t.get("symbol") or "")
        if not symbol.endswith("_USDT"):
            continue
        turnover = _num(t.get("amount24") or t.get("amount"))
        price = _num(t.get("lastPrice") or t.get("last"))
        if turnover < MIN_TURNOVER_USDT or price <= 0:
            continue
        move = _num(t.get("riseFallRate"))
        if abs(move) <= 1:
            move *= 100
        eligible.append((turnover, abs(move), symbol, t, price))
    # Rotate through the complete liquid universe over successive scan
    # cycles; reserve a small lane for the strongest current 24h movers.
    eligible.sort(key=lambda x: (x[0], x[1]), reverse=True)
    if eligible:
        cycle_seconds = max(300, int(config.SCAN_INTERVAL_MINUTES) * 60)
        cycle = int(time.time() // cycle_seconds)
        start = (cycle * MAX_SYMBOLS_PER_CYCLE) % len(eligible)
        selected = [
            eligible[(start + offset) % len(eligible)]
            for offset in range(min(MAX_SYMBOLS_PER_CYCLE, len(eligible)))
        ]
    else:
        selected = []
    selected_symbols = {x[2] for x in selected}
    movers = sorted(eligible, key=lambda x: x[1], reverse=True)
    for item in movers:
        if item[2] not in selected_symbols:
            selected.append(item)
            selected_symbols.add(item[2])
        if len(selected) >= MAX_SYMBOLS_PER_CYCLE + ALWAYS_MOVERS_PER_CYCLE:
            break

    watches, rejections = [], []
    for turnover, day_move, symbol, ticker, last_price in selected:
        try:
            candles = exchange.analysis_klines(symbol, "Hour4", 60)
            setup = analyze_weekly_pullback(candles)
            if not setup or not setup["trend_intact"]:
                continue
            intraday_candles = exchange.analysis_klines(symbol, "Min15", 50)
            intraday = analyze_intraday_wick(intraday_candles)
            if intraday:
                setup["intraday_breakdown"] = intraday["breakdown"]
                setup["intraday_breakdown_level"] = intraday["breakdown_level"]
                if intraday["rejection"] and not setup["rejection"]:
                    setup["rejection"] = True
                    setup["upper_wick_pct"] = intraday["upper_wick_pct"]
                    setup["volume_ratio"] = intraday["volume_ratio"]
                    setup["wick_timeframe"] = "15D"
            if setup["rejection"] and not setup.get("wick_timeframe"):
                setup["wick_timeframe"] = "4S"
            # Query the live order book only after a weekly pullback and a
            # confirmed closed-candle wick rejection.
            book_summary = None
            if setup["rejection"]:
                book = exchange.order_book(symbol, limit=30)
                try:
                    contract_size = exchange.contract_size(symbol)
                except Exception as exc:
                    contract_size = None
                    log.warning("%s contractSize alınamadı; emir defteri USDT'ye çevrilmeyecek: %s", symbol, exc)
                book_summary = summarize_order_book(book, setup["price"], contract_size)
                liquidation_map = _coinglass_liquidation_zones(symbol, setup["price"])
                if book_summary is not None:
                    book_summary["liquidation_map"] = liquidation_map
            item = (symbol, setup, turnover, day_move, book_summary, ticker)
            watches.append(item)
            if setup["rejection"]:
                rejections.append(item)
        except Exception as exc:
            log.debug("Haftalık radar %s atlandı: %s", symbol, exc)

    # Weekly gainers in a controlled correction remain on watch even before a
    # rejection wick appears. Keep this lane separate from actionable SHORTs.
    sent = 0
    rejection_symbols = {x[0] for x in rejections}
    for symbol, s, turnover, day_move, book, ticker in sorted(
        (x for x in watches if x[0] not in rejection_symbols),
        key=lambda x: (x[1]["weekly_change"], x[1]["drawdown"]), reverse=True
    )[:3]:
        if not allowed_signal(f"gencay_weekly_watch:{symbol}", price=s["price"]):
            continue
        message = (
            f"👀 GENCAY HAFTALIK TAKİP — {symbol.replace('_','')}\n"
            f"7G yükseliş: %{s['weekly_change']:.1f} | Zirveden düzeltme: %{s['drawdown']:.1f}\n"
            f"Son fiyat: {s['price']:.8g} | 4S EMA20: {s['ema20']:.8g}\n"
            "Durum: Haftalık yükseliş sonrası kontrollü düzeltme izleniyor. "
            "Henüz tepe reddi veya SHORT sinyali yok; yeniden ivmelenme ve aşağı kırılım takip edilecek."
        )
        try:
            bot.send(message, config.SHORT_TOPIC_ID)
            sent += 1
        except Exception:
            log.exception("Haftalık izleme Telegram gönderimi başarısız: %s", symbol)

    for symbol, s, turnover, day_move, book, ticker in sorted(
        rejections, key=lambda x: (x[1]["weekly_change"], x[1]["upper_wick_pct"]), reverse=True
    )[:5]:
        if not allowed_signal(f"gencay_topwatch:{symbol}", price=s["price"]):
            continue
        oi = _num(ticker.get("holdVol"))
        funding = _num(ticker.get("fundingRate"))
        book_text = "Emir defteri alınamadı"
        if book:
            if book.get("ask_notional") is not None and book.get("bid_notional") is not None:
                book_text = (
                    f"Anlık satış/alış derinliği (±%2,5): {book['ask_notional']:,.0f}$ / "
                    f"{book['bid_notional']:,.0f}$"
                )
            else:
                book_text = (
                    f"Anlık satış/alış derinliği: {book['ask_contracts']:,.0f} / "
                    f"{book['bid_contracts']:,.0f} kontrat (contractSize yok; USDT karşılığı hesaplanmadı)"
                )
            if book.get("sell_wall_price") and book.get("sell_wall_usdt") is not None:
                book_text += f" | En büyük görünen satış kademesi: {book['sell_wall_price']:.8g} ({book['sell_wall_usdt']:,.0f}$)"
            elif book.get("sell_wall_price") and book.get("sell_wall_contracts") is not None:
                book_text += f" | En büyük görünen satış kademesi: {book['sell_wall_price']:.8g} ({book['sell_wall_contracts']:,.0f} kontrat)"
            if book.get("age_seconds") is not None:
                book_text += f" | Veri yaşı: {book['age_seconds']:.0f} sn"
        liquidation_text = format_liquidation_zones(book.get("liquidation_map") if book else None)
        message = (
            f"🪤 GENCAY TEPE / LİKİDİTE İZLEME — {symbol.replace('_','')}\n"
            f"7G yükseliş: %{s['weekly_change']:.1f} | Zirveden düzeltme: %{s['drawdown']:.1f}\n"
            f"Son fiyat: {s['price']:.8g} | {s.get('wick_timeframe','4S')} üst fitil: %{s['upper_wick_pct']:.0f}\n"
            f"Önceki tepe üstü süpürme: EVET | Hacim: {s['volume_ratio']:.2f}x\n"
            f"{book_text}\n"
            f"OI (kontrat): {oi:,.0f} | Fonlama: %{funding*100:.4f}\n"
            f"4S tabanı: {s['breakdown_level']:.8g} | 15D taban kırılımı: {'EVET' if s.get('intraday_breakdown') else 'HAYIR'}\n"
            f"{liquidation_text}\n\n"
            "DURUM: TEPE REDDİ İZLEME. Bu henüz SHORT sinyali değil. "
            "SHORT için 15D taban altı kapanış ve 4S trend kırılımı teyidi beklenir.\n"
            "Not: Emir defteri anlık ve çekilebilir; görünen satış kademesi likidasyon seviyesi değildir. "
            "Likidasyon haritası verisi olmadan bu bölge yalnızca fiyat/fitil kaynaklı tahmini stop havuzudur."
        )
        try:
            bot.send(message, config.SHORT_TOPIC_ID)
            sent += 1
        except Exception:
            log.exception("Tepe radar Telegram gönderimi başarısız: %s", symbol)

    log.info(
        "Haftalık/tepe radarı: %s sözleşme incelendi, %s haftalık düzeltme adayı, %s üst-fitil reddi, %s uyarı gönderildi.",
        len(selected), len(watches), len(rejections), sent,
    )
    return {"scanned": len(selected), "watches": len(watches), "rejections": len(rejections), "sent": sent}
