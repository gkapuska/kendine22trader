import time, logging
from collections import Counter
from app import config
from app.exchange.mexc_client import MexcClient
from app.analysis.scoring import evaluate
from app.analysis.volume_breakout import evaluate_volume_breakout
from app.utils.state import allowed_signal
from app.performance import PerformanceStore

log = logging.getLogger(__name__)
SCAN_TIMEFRAME = "1H"
MIN_SIGNAL_SCORE = 60
MAX_SIGNALS_PER_SCAN = 4
SCAN_UNIVERSE_LIMIT = min(max(config.MAX_COINS, 300), 350)
MIN_TURNOVER_USDT = 50_000
# Non-crypto / tokenized equity and index contracts must never enter this bot.
NON_CRYPTO_MARKERS = (
    "STOCK", "EQUITY", "SHARE", "ETF", "INDEX", "NASDAQ", "NYSE",
    "SP500", "S&P", "DOWJONES", "DJI", "NIKKEI",
)
NON_CRYPTO_SYMBOLS = {
    "MRVLSTOCK_USDT", "NVDASTOCK_USDT", "TSLASTOCK_USDT",
    "AAPLSTOCK_USDT", "AMZNSTOCK_USDT", "GOOGSTOCK_USDT",
    "META_STOCK_USDT", "MSFTSTOCK_USDT",
}

def is_crypto_contract(symbol):
    if not symbol.endswith("_USDT") or symbol in NON_CRYPTO_SYMBOLS:
        return False
    base = symbol[:-5].upper()
    return not any(marker in base for marker in NON_CRYPTO_MARKERS)


MEGACAP_SYMBOLS = {
    "BTC_USDT", "ETH_USDT", "SOL_USDT", "DOGE_USDT", "XRP_USDT",
    "BNB_USDT", "TRX_USDT", "ADA_USDT", "LTC_USDT", "BCH_USDT",
    "LINK_USDT", "AVAX_USDT", "DOT_USDT", "TON_USDT", "SUI_USDT",
    "HYPE_USDT", "XLM_USDT", "ETC_USDT", "UNI_USDT", "NEAR_USDT",
    # Tokenized precious metals / commodity-linked contracts are outside this crypto-only scanner.
    "XAU_USDT", "XAUT_USDT", "PAXG_USDT", "XAG_USDT", "GOLD_USDT", "SILVER_USDT",
}


class Scanner:
    def __init__(self, bot):
        self.bot = bot
        self.exchange = MexcClient()
        self.performance = PerformanceStore()
        self.performance.initialize()

    def _universe(self, tickers):
        eligible = []
        for ticker in tickers:
            symbol = ticker.get("symbol", "")
            if not is_crypto_contract(symbol) or symbol in MEGACAP_SYMBOLS:
                continue
            try:
                turnover = float(ticker.get("amount24") or ticker.get("amount") or 0)
                move = float(ticker.get("riseFallRate") or 0)
                if abs(move) <= 1:
                    move *= 100
            except (TypeError, ValueError):
                continue
            if turnover < MIN_TURNOVER_USDT:
                continue
            if abs(move) > 100:
                continue
            eligible.append({"symbol": symbol, "turnover": turnover, "move": move, "move_abs": abs(move)})
        # Reserve 100 slots for the strongest 24h movers (both directions).
        # Rank these by absolute price move first, not by turnover, so a fast
        # dump/pump cannot be crowded out by quieter high-volume contracts.
        movers = sorted(
            (x for x in eligible if x["move_abs"] >= 8.0),
            key=lambda x: (x["move_abs"], x["turnover"]),
            reverse=True,
        )
        mover_quota = min(100, SCAN_UNIVERSE_LIMIT)
        selected = movers[:mover_quota]
        used = {x["symbol"] for x in selected}
        remaining = [x for x in eligible if x["symbol"] not in used]
        # Fill the rest with liquid contracts; among comparable turnover,
        # prefer larger 24h movement so active coins are scanned sooner.
        remaining.sort(key=lambda x: (
            0 if 300_000 <= x["turnover"] <= 25_000_000 else 1,
            -x["turnover"],
            -x["move_abs"],
        ))
        selected.extend(remaining[:SCAN_UNIVERSE_LIMIT-len(selected)])
        return [(x["move_abs"], x["turnover"], x["symbol"], x["move"]) for x in selected[:SCAN_UNIVERSE_LIMIT]]
    def scan_once(self, side_filter=None):
        tickers = self.exchange.tickers()
        # Fresh ticker snapshot is also used to invalidate stale ZIP breakouts.
        ticker_prices = {}
        for ticker in tickers:
            symbol = ticker.get("symbol", "")
            try:
                px = float(ticker.get("lastPrice") or ticker.get("last") or 0)
                if px > 0:
                    ticker_prices[symbol] = px
            except (TypeError, ValueError):
                pass
        candidates = self._universe(tickers)
        log.info("Altcoin potansiyel tarama evreni: %s coin (mega-cap hariç, genişletilmiş volatilite + işlem yapılabilir hacim).", len(candidates))
        selected_symbols = {item[2] for item in candidates}
        missed_movers = []
        for ticker in tickers:
            symbol = ticker.get("symbol", "")
            if not is_crypto_contract(symbol) or symbol in selected_symbols:
                continue
            try:
                move = float(ticker.get("riseFallRate") or 0)
                if abs(move) <= 1:
                    move *= 100
                turnover = float(ticker.get("amount24") or ticker.get("amount") or 0)
            except (TypeError, ValueError):
                continue
            if abs(move) >= 10:
                missed_movers.append((abs(move), symbol, move, turnover))
        for _, symbol, move, turnover in sorted(missed_movers, reverse=True)[:20]:
            log.info("EVRENE ALINMADI %s: 24H=%+.2f%% turnover=%.0f (tarama kotası/likidite filtresi/harici liste)",
                     symbol, move, turnover)

        signals = []
        zip_signals = []
        analyzed = 0
        rejected = Counter()
        closed_candles = {}
        for daily_move, turnover, symbol, _ in candidates:
            try:
                candles_1h = self.exchange.analysis_klines(symbol, "Min60", 150)
                if len(candles_1h) >= 2:
                    closed_candles[symbol] = candles_1h[-2]

                candles_15m = self.exchange.analysis_klines(symbol, "Min15", 100)
                result = evaluate(symbol, candles_1h, {}, timeframe=SCAN_TIMEFRAME,
                                  confirm_candles=candles_15m)
                zip_result = evaluate_volume_breakout(candles_1h[:-1])
                if zip_result and zip_result.get("side") and (
                    side_filter is None or side_filter == zip_result["side"]
                ):
                    # A breakout is not actionable after price has fallen back
                    # through its boundary or drifted materially from its close.
                    live_price = ticker_prices.get(symbol)
                    entry = float(zip_result.get("entry") or zip_result.get("price") or 0)
                    side = zip_result["side"]
                    boundary = float(zip_result["channel_high"] if side == "LONG" else zip_result["channel_low"])
                    stale = live_price is None or entry <= 0
                    if not stale:
                        drift_pct = abs(live_price / entry - 1) * 100
                        failed_breakout = live_price <= boundary if side == "LONG" else live_price >= boundary
                        stale = drift_pct > 0.75 or failed_breakout
                        if stale:
                            log.info(
                                "ZIP breakout invalidated %s %s: entry=%.8g live=%.8g drift=%.2f%% boundary=%.8g",
                                symbol, side, entry, live_price, drift_pct, boundary,
                            )
                    if not stale:
                        zip_signals.append((symbol, side, zip_result))
                if not result:
                    continue
                analyzed += 1
                if not result["long_valid"]:
                    rejected.update(result.get("long_diagnostics", [])[:3])
                if not result["short_valid"]:
                    rejected.update(result.get("short_diagnostics", [])[:3])
                # Keep an auditable trail for meaningful daily movers so missed
                # names (e.g. +20% coins) can be traced to universe vs. setup gates.
                if abs(daily_move) >= 10:
                    log.info(
                        "HAREKETLİ COIN %s: 24H=%+.2f%% LONG=%s (%s) SHORT=%s (%s)",
                        symbol, daily_move, result["long_valid"],
                        " | ".join(result.get("long_diagnostics", [])[:4]),
                        result["short_valid"],
                        " | ".join(result.get("short_diagnostics", [])[:4]),
                    )
                if side_filter in (None, "LONG") and result["long_valid"] and result["long_score"] >= MIN_SIGNAL_SCORE:
                    signals.append((result["long_score"], symbol, "LONG", result))
                if side_filter in (None, "SHORT") and result["short_valid"] and result["short_score"] >= MIN_SIGNAL_SCORE:
                    signals.append((result["short_score"], symbol, "SHORT", result))
            except Exception as exc:
                log.warning("%s taraması atlandı: %s", symbol, exc)
            time.sleep(0.2)

        resolved = self.performance.evaluate_open_signals(closed_candles)
        if resolved:
            log.info("Performans takipçisi %s sinyali sonuçlandırdı.", resolved)
        signals.sort(key=lambda item: item[0], reverse=True)
        sent = 0
        if side_filter != "ACCUMULATION":
            for score, symbol, side, result in signals:
                if sent >= MAX_SIGNALS_PER_SCAN:
                    break
                clean = symbol.replace("_", "")
                if not allowed_signal(f"{side[0]}:{clean}", price=result["price"], atr=result["atr"]):
                    continue
                topic = config.LONG_TOPIC_ID if side == "LONG" else config.SHORT_TOPIC_ID
                try:
                    self.bot.send(self.format_signal(result, side), topic)
                    trade = result["long_trade" if side == "LONG" else "short_trade"]
                    targets = trade.get("targets", [])
                    target = targets[0].get("price") if targets else None
                    self.performance.record_signal(
                        symbol=symbol, side=side, strategy="trend_v1", timeframe=SCAN_TIMEFRAME,
                        entry=result["price"], stop=result["long_sl" if side == "LONG" else "short_sl"],
                        target=target, rsi_value=result.get("rsi"), volume_value=result.get("volume_ratio"),
                        snapshot={"score": score, "change_1h": result.get("change_1h"), "change_24h": result.get("change_24h")},
                        source_key=f"trend_v1:{symbol}:{side}:{result.get('trigger_time')}"
                    )
                    sent += 1
                    time.sleep(3.2)
                except Exception as exc:
                    log.warning("%s %s Telegram send failed: %s", symbol, side, exc)
        zip_sent = 0
        # ZIP strategy shares this scanner and Telegram client; it never starts
        # a second getUpdates poller or a parallel bot process.
        if config.AUTO_SIGNALS_ENABLED and side_filter != "ACCUMULATION":
            for symbol, side, item in sorted(
                zip_signals, key=lambda x: x[2].get("volume_ratio", 0), reverse=True
            ):
                if zip_sent >= 2:
                    break
                clean = symbol.replace("_", "")
                if not allowed_signal(f"ZIP:{side[0]}:{clean}", price=item["entry"], atr=item["atr"]):
                    continue
                topic = config.LONG_TOPIC_ID if side == "LONG" else config.SHORT_TOPIC_ID
                try:
                    self.bot.send(self.format_zip_signal(symbol, item), topic)
                    self.performance.record_signal(
                        symbol=symbol, side=side, strategy="zip_breakout_v1", timeframe=SCAN_TIMEFRAME,
                        entry=item["entry"], stop=item["stop"], target=item["tp1"],
                        volume_value=item.get("volume_ratio"),
                        snapshot={"kind": item.get("kind"), "risk_pct": item.get("risk_pct"), "pressure_proxy": item.get("pressure_proxy")},
                        source_key=f"zip_breakout_v1:{symbol}:{side}:{closed_candles.get(symbol, {}).get('time')}"
                    )
                    zip_sent += 1
                    time.sleep(3.2)
                except Exception as exc:
                    log.warning("ZIP %s %s Telegram send failed: %s", symbol, side, exc)

        summary = (
            f"Veri kaynağı: {self.exchange.provider or 'bilinmiyor'}\n"
            f"İncelenen: {analyzed}/{len(candidates)} sözleşme\n"
            f"Teyitli aday: {len(signals)} (gönderilen {sent}; tarama başına üst sınır {MAX_SIGNALS_PER_SCAN})\n"
            f"ZIP hacim/kırılım: {len(zip_signals)} aday (gönderilen {zip_sent}; sınır 2)"
        )
        log.info("Tarama tamamlandı: %s incelenen/%s evren, %s teyitli aday, %s sinyal.", analyzed, len(candidates), len(signals), sent)
        if rejected:
            log.info("En sık eleme nedenleri: %s", " | ".join(f"{reason}: {count}" for reason, count in rejected.most_common(8)))
        return summary

    @staticmethod
    def _level_text(level):
        if not level:
            return "Bulunamadı"
        return f"{level['price']:.8g} ({level['label']})"


    @staticmethod
    def _pattern_text(patterns):
        if not patterns:
            return "Belirgin formasyon yok"
        return "\\n".join(
            f"• {p['name']} — {p['bias']} | Durum: {p['status']} | "
            f"Boyun/çizgi: {p['level']:.8g} | Fiyat: {p['price']:.8g} | {p['detail']}"
            for p in patterns[:4]
        )

    @staticmethod
    def format_zip_signal(symbol, item):
        side = item["side"]
        emoji = "🟢" if side == "LONG" else "🔴"
        return (
            f"{emoji} ZIP HACİM/KIRILIM — {symbol.replace('_', '')} {side}\n"
            f"Referans giriş: {item['entry']:.8g}\n"
            f"Stop: {item['stop']:.8g} (%{item['risk_pct']:.2f} mesafe)\n"
            f"TP1: {item['tp1']:.8g} (1.5R) | TP2: {item['tp2']:.8g} (3R)\n"
            f"Kanal: {item['channel_low']:.8g} – {item['channel_high']:.8g} "
            f"(%{item['channel_width_pct']:.2f})\n"
            f"Hacim: {item['volume_ratio']:.2f}x | Kırılım mumu kapanış konumu: %{item.get('breakout_close_location_pct', 0):.0f} | Mum baskısı proxy: {item['pressure_proxy']:+.2f}\n"
            "Bu ek stratejinin referans seviyeleridir; emir gönderilmez. Mum baskısı gerçek CVD değildir."
        )

    @staticmethod
    def format_signal(r, side):
        score = r["long_score"] if side == "LONG" else r["short_score"]
        reasons = r["long_reasons"] if side == "LONG" else r["short_reasons"]
        entry = r["long_entry"] if side == "LONG" else r["short_entry"]
        stop = r["long_sl"] if side == "LONG" else r["short_sl"]
        trade = r["long_trade"] if side == "LONG" else r["short_trade"]
        targets = trade["targets"]
        target_text = " | ".join(
            f"TP{i}: {item['price']:.8g} ({item['r_multiple']:.1f}R, {item['label']})"
            for i, item in enumerate(targets, 1)
        ) or "Yapısal pivot hedefi yok"
        target_text += "".join(
            f" | TP{i}: Yok (pivot verisi yetersiz)"
            for i in range(len(targets) + 1, 4)
        )
        levels = r["levels"]
        reason_text = "\n".join("• " + x for x in reasons)
        rsi_text = f"{r['rsi']:.1f}" if r["rsi"] is not None else "Veri yok"
        above = " | ".join(f"{x['price']:.8g} {x['label']}" for x in levels["levels_above"][:3]) or "Yok"
        below = " | ".join(f"{x['price']:.8g} {x['label']}" for x in levels["levels_below"][:3]) or "Yok"
        return (
            f"🚨 TEYİTLİ {side} — {r['symbol'].replace('_','')}\n"
            f"Teknik uyum skoru: {score}/100 (başarı yüzdesi değildir)\n"
            f"Referans giriş: {entry:.8g}\n"
            f"Stop: {stop:.8g} (stop mesafesi %{trade['risk_pct']:.1f})\n"
            f"Hedefler: {target_text}\n"
            f"RSI(14) 1H: {rsi_text} | Hacim: {r['volume_ratio']:.2f}x\n"
            f"1H değişim: {r['change_1h']:+.2f}% | 24H: {r['change_24h']:+.2f}%\n\n"
            f"Formasyonlar (1H): {Scanner._pattern_text(r.get('patterns', []))}\n\n"
            f"⬆️ Üst likidite/direnç adayları: {above}\n"
            f"⬇️ Alt likidite/destek adayları: {below}\n"
            f"Yakın destek: {Scanner._level_text(levels['support'])}\n"
            f"Yakın direnç: {Scanner._level_text(levels['resistance'])}\n\n"
            f"Teyitler:\n{reason_text}\n\n"
            "Sinyal koşulları: 1H trend + kırılım/devam hacmi + 15m teyit + aşırı yükseliş filtresi. "
            "Likidite seviyeleri teknik tahmindir; gerçek tasfiye emirleri değildir."
        )
