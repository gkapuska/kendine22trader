import time, logging
from collections import Counter
from app import config
from app.exchange.mexc_client import MexcClient
from app.analysis.scoring import evaluate
from app.utils.state import allowed_signal
from app.performance import PerformanceStore

log = logging.getLogger(__name__)
SCAN_TIMEFRAME = "1H"
MIN_SIGNAL_SCORE = 65
MAX_SIGNALS_PER_SCAN = 1
MAX_SIGNALS_PER_DAY = 6
SCAN_UNIVERSE_LIMIT = 600
MIN_TURNOVER_USDT = 10_000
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

NON_CRYPTO_BASES = {
    # Tokenized equities / indices that may be listed among MEXC contracts.
    "NVIDIA", "NVDA", "APPLE", "AAPL", "TESLA", "TSLA", "MICROSOFT", "MSFT",
    "AMAZON", "AMZN", "GOOGLE", "GOOG", "ALPHABET", "META", "FACEBOOK",
    "COINBASE", "COIN", "MSTR", "MICROSTRATEGY", "AMD", "INTEL", "INTC",
    "PALANTIR", "PLTR", "NETFLIX", "NFLX", "ORACLE", "CRM", "SALESFORCE",
    "BROADCOM", "AVGO", "ARM", "QCOM", "QUALCOMM", "DISNEY", "DIS",
    "BERKSHIRE", "JPMORGAN", "JPM", "GOLDMAN", "GS", "SP500", "US30",
}

def is_crypto_contract(symbol):
    symbol = str(symbol or "").upper()
    if not symbol.endswith("_USDT") or symbol in NON_CRYPTO_SYMBOLS:
        return False
    base = symbol[:-5]
    if base in NON_CRYPTO_BASES:
        return False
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
        self.started_at = time.time()
        self.scan_count = 0
        self.last_scan_at = None
        self.last_scan_universe = 0
        self.last_scan_analyzed = 0
        self.last_radar_stats = {}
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
            if abs(move) > 1000:
                continue
            eligible.append({"symbol": symbol, "turnover": turnover, "move": move, "move_abs": abs(move)})
        # Reserve 250 slots for the strongest 24h movers (both directions).
        # Rank these by absolute price move first, not by turnover, so a fast
        # dump/pump cannot be crowded out by quieter high-volume contracts.
        movers = sorted(
            (x for x in eligible if x["move_abs"] >= 4.0),
            key=lambda x: (x["move_abs"], x["turnover"]),
            reverse=True,
        )
        mover_quota = min(250, SCAN_UNIVERSE_LIMIT)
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
        candidates = self._universe(tickers)
        self.scan_count += 1
        self.last_scan_universe = len(candidates)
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
        analyzed = 0
        rejected = Counter()
        closed_candles = {}
        for daily_move, turnover, symbol, _ in candidates:
            try:
                candles_1h = self.exchange.analysis_klines(symbol, "Min60", 150)
                if len(candles_1h) >= 2:
                    closed_candles[symbol] = candles_1h[-2]

                try:
                    candles_15m = self.exchange.analysis_klines(symbol, "Min15", 100)
                except Exception as exc:
                    # 1H MEXC setup remains usable when a 15m candle request is temporarily unavailable.
                    candles_15m = []
                    log.debug("%s 15m MEXC teyidi alınamadı; 1H sinyal kurallarıyla devam: %s", symbol, exc)
                result = evaluate(symbol, candles_1h, {}, timeframe=SCAN_TIMEFRAME,
                                  confirm_candles=candles_15m)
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

        # Keep monitoring open paper signals even if a coin leaves today's scan universe.
        for open_symbol in self.performance.open_symbols():
            if open_symbol in closed_candles:
                continue
            try:
                open_candles = self.exchange.analysis_klines(open_symbol, "Min60", 3)
                if len(open_candles) >= 2:
                    closed_candles[open_symbol] = open_candles[-2]
            except Exception as exc:
                log.warning("Açık sinyal mum verisi alınamadı %s: %s", open_symbol, exc)
        resolved = self.performance.evaluate_open_signals(closed_candles)
        if resolved:
            log.info("Performans takipçisi %s sinyali sonuçlandırdı.", resolved)
        # Keep the strongest timeframe result per symbol and direction.
        best = {}
        for item in signals:
            key = (item[1], item[2])
            if key not in best or item[0] > best[key][0]:
                best[key] = item
        signals = sorted(best.values(), key=lambda item: item[0], reverse=True)
        sent = 0
        daily_count = 0
        if side_filter != "ACCUMULATION":
            daily_count = self.performance.count_today_signals()
            daily_remaining = max(0, MAX_SIGNALS_PER_DAY - daily_count)
            scan_limit = min(MAX_SIGNALS_PER_SCAN, daily_remaining)
            for score, symbol, side, result in signals:
                if sent >= scan_limit:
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
                        symbol=symbol, side=side, strategy="gencay_unified_v1", timeframe=result.get("timeframe", SCAN_TIMEFRAME),
                        entry=result["price"], stop=result["long_sl" if side == "LONG" else "short_sl"],
                        target=target, rsi_value=result.get("rsi"), volume_value=result.get("volume_ratio"),
                        snapshot={"score": score, "change_1h": result.get("change_1h"), "change_24h": result.get("change_24h")},
                        source_key=f"gencay_unified_v1:{symbol}:{side}:{result.get('trigger_time')}"
                    )
                    sent += 1
                    time.sleep(3.2)
                except Exception as exc:
                    log.warning("%s %s Telegram send failed: %s", symbol, side, exc)

        summary = (
            f"Veri kaynağı: {self.exchange.provider or 'bilinmiyor'}\n"
            f"İncelenen: {analyzed}/{len(candidates)} sözleşme\n"
            f"Teyitli 1S aday: {len(signals)} (gönderilen {sent}; tarama başına {MAX_SIGNALS_PER_SCAN}, günlük kalan {max(0, MAX_SIGNALS_PER_DAY - daily_count - sent)})\n"
        )
        self.last_scan_at = time.time()
        self.last_scan_analyzed = analyzed
        log.info("Tarama tamamlandı: %s incelenen/%s evren, %s teyitli 1S aday, %s sinyal (günlük %s/%s).", analyzed, len(candidates), len(signals), sent, daily_count + sent, MAX_SIGNALS_PER_DAY)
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
    def format_signal(r, side):
        entry = r["long_entry"] if side == "LONG" else r["short_entry"]
        stop = r["long_sl"] if side == "LONG" else r["short_sl"]
        trade = r["long_trade"] if side == "LONG" else r["short_trade"]
        targets = trade.get("targets", [])
        target_text = " | ".join(
            f"TP{i}: {item['price']:.8g}"
            for i, item in enumerate(targets, 1)
        ) or "Henüz doğrulanmış hedef yok"
        fib = r.get("fibonacci_long" if side == "LONG" else "fibonacci_short")
        if fib:
            retracements = "\n".join(
                "• Fib %.3f: %.8g (%s)" % (
                    item["ratio"], item["price"],
                    "destek" if item["price"] < entry else "direnç"
                )
                for item in fib["retracements"]
            )
            extensions = "\n".join(
                "• Fib %.3f: %.8g" % (item["ratio"], item["price"])
                for item in fib["extensions"]
            )
            fib_text = (
                "Swing dip %.8g → tepe %.8g\n" % (fib["swing_low"], fib["swing_high"])
                + "Geri çekilme seviyeleri:\n" + retracements
                + "\nUzatma hedefleri:\n" + extensions
            )
        else:
            fib_text = "Yeterli sıralı swing verisi yok; Fibonacci hesaplanmadı."
        pair = r["symbol"].replace("_", "")
        pumpglass_chart = "https://pumpglass.com/charts/" + pair
        pumpglass_heatmap = "https://pumpglass.com/heatmap/" + pair
        return (
            f"📍 GENCAY {side} — {pair}\n"
            f"GİRİŞ: {entry:.8g}\n"
            f"STOP: {stop:.8g}\n"
            f"HEDEFLER: {target_text}\n"
            f"Risk mesafesi: %{trade.get('risk_pct', 0):.1f}\n\n"
            f"FIBONACCI DESTEK / DİRENÇ:\n{fib_text}\n\n"
            f"PumpGlass grafik: {pumpglass_chart}\n"
            f"PumpGlass likidasyon haritası: {pumpglass_heatmap}\n\n"
            "GELİŞME: Pozisyon takipte. Hedef/stop durumu değiştikçe güncelleme yapılır.\n"
            "SONUÇ: Kapanış gerçekleştiğinde net sonuç ayrıca bildirilir."
        )
