import logging
from app import config
from app.scanner import is_crypto_contract
from app.analysis.scoring import evaluate, analyze_open_position
from app.analysis.indicators import rsi

log = logging.getLogger(__name__)
MIN_TURNOVER = 50_000


class Commands:
    def __init__(self, bot, scanner):
        self.bot, self.scanner = bot, scanner

    def authorized(self, message):
        user = message.get("from", {})
        uid = str(user.get("id", ""))
        if config.ALLOWED_USER_IDS:
            return uid in config.ALLOWED_USER_IDS
        return config.OPEN_TO_GROUP_MEMBERS

    @staticmethod
    def _symbol(value):
        raw = value.upper().strip().replace(".P", "").replace("/", "_").replace("-", "_")
        if raw.endswith("USDT") and not raw.endswith("_USDT"):
            raw = raw[:-4] + "_USDT"
        elif raw and not raw.endswith("_USDT"):
            raw += "_USDT"
        return raw

    @staticmethod
    def _number(value):
        try:
            return float(value.replace(",", "."))
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _change(ticker):
        value = float(ticker.get("riseFallRate") or 0)
        return value * 100 if abs(value) <= 1 else value

    def _eligible_tickers(self, min_turnover=MIN_TURNOVER):
        rows = []
        for ticker in self.scanner.exchange.tickers():
            symbol = ticker.get("symbol", "")
            if not is_crypto_contract(symbol):
                continue
            try:
                turnover = float(ticker.get("amount24") or ticker.get("amount") or 0)
                price = float(ticker.get("lastPrice") or ticker.get("last") or 0)
                change = self._change(ticker)
            except (TypeError, ValueError):
                continue
            if turnover >= min_turnover and price > 0 and abs(change) <= 200:
                rows.append({"symbol": symbol, "turnover": turnover, "price": price, "change": change})
        return rows

    def build_rsi_map(self):
        candidates = sorted(self._eligible_tickers(), key=lambda x: (x["turnover"], abs(x["change"])), reverse=True)[:30]
        rows = []
        for item in candidates:
            symbol = item["symbol"]
            try:
                vals = []
                for timeframe in ("Min15", "Min60", "Hour4"):
                    candles = self.scanner.exchange.analysis_klines(symbol, timeframe, 80)
                    vals.append(rsi([float(c["close"]) for c in candles[:-1]], 14))
                r15, r1h, r4h = vals
                # Show strength only: weak/oversold RSI names are deliberately excluded.
                if r1h is None or r4h is None or r1h < 55 or r4h < 50:
                    continue
                rows.append((r1h, r4h, r15 or 0, item))
            except Exception as exc:
                log.warning("RSI map %s skipped: %s", symbol, exc)
        rows.sort(key=lambda x: (x[0], x[1], x[3]["change"]), reverse=True)
        if not rows:
            return "Şu an güçlü RSI koşulunu sağlayan yeterli coin bulunamadı. Düşük RSI'lı coinler özellikle listelenmez."
        provider = getattr(self.scanner.exchange, "provider", "piyasa verisi")
        lines = [f"📈 GENCAY RSI MOMENTUM LİSTESİ · {provider}",
                 "Yalnızca güçlü RSI'lı coinler · 1S RSI'ya göre sıralı", ""]
        for i, (r1h, r4h, r15, item) in enumerate(rows[:15], 1):
            lines.append(f"{i}. {item['symbol'].replace('_USDT','')}  | RSI 15dk {r15:.0f} · 1S {r1h:.0f} · 4S {r4h:.0f} | 24S {item['change']:+.1f}% | Hacim {item['turnover']:,.0f}$")
        lines.append("\nRSI güçlü momentum takibi içindir; tek başına giriş sinyali değildir.")
        return "\n".join(lines)

    def build_top_hunter(self):
        candidates = sorted(self._eligible_tickers(), key=lambda x: (abs(x["change"]), x["turnover"]), reverse=True)[:30]
        found = []
        for item in candidates:
            try:
                candles = self.scanner.exchange.analysis_klines(item["symbol"], "Hour4", 70)
                closed = candles[:-1]
                if len(closed) < 60:
                    continue
                closes = [float(c["close"]) for c in closed]
                vols = [float(c.get("amount") or c.get("vol") or 0) for c in closed]
                start = closes[-61] if len(closes) >= 61 else closes[0]
                rise = (closes[-1] / start - 1) * 100 if start else 0
                positive = sum(1 for a, b in zip(closes[-61:], closes[-60:]) if b > a)
                recent_vol = sum(vols[-3:]) / 3 if len(vols) >= 3 else 0
                prior_vol = sum(vols[-15:-3]) / 12 if len(vols) >= 15 else 0
                depletion = recent_vol / prior_vol if prior_vol > 0 else 1
                if rise >= 20 and positive >= 36 and depletion <= 0.75:
                    found.append((rise, depletion, item, closes[-1]))
            except Exception as exc:
                log.warning("Tepe avcısı %s skipped: %s", item["symbol"], exc)
        found.sort(key=lambda x: (x[1], -x[0]))
        if not found:
            return "Tepe avcısı: Son yaklaşık 10 günlük yükseliş ve hacim zayıflaması koşullarını birlikte sağlayan coin bulunamadı."
        lines = ["🪤 GENCAY TEPE AVCISI", "10 günlük yükseliş + son mumlarda hacim zayıflaması izleniyor.", ""]
        for i, (rise, depletion, item, price) in enumerate(found[:12], 1):
            lines.append(f"{i}. {item['symbol'].replace('_USDT','')} | 10G yükseliş: yaklaşık %{rise:.1f} | Hacim oranı: {depletion:.2f}x | Fiyat: {price:.8g} | 24S hacim: {item['turnover']:,.0f}$")
        lines.append("\nBunlar SHORT izleme adaylarıdır; düşüş teyidi ve uygun stop oluşmadan işlem sinyali sayılmaz.")
        return "\n".join(lines)

    def build_accumulation(self):
        candidates = sorted(self._eligible_tickers(), key=lambda x: x["turnover"], reverse=True)[:35]
        found = []
        for item in candidates:
            try:
                candles = self.scanner.exchange.analysis_klines(item["symbol"], "Hour4", 190)
                closed = candles[:-1]
                if len(closed) < 180:
                    continue
                closes = [float(c["close"]) for c in closed]
                vols = [float(c.get("amount") or c.get("vol") or 0) for c in closed]
                window = closes[-180:]
                low, high = min(window), max(window)
                if low <= 0:
                    continue
                range_pct = (high / low - 1) * 100
                position_in_range = (closes[-1] - low) / (high - low) if high > low else 0
                base_vol = sum(vols[-48:-6]) / 42 if len(vols) >= 48 else 0
                recent_vol = sum(vols[-6:]) / 6
                volume_ratio = recent_vol / base_vol if base_vol > 0 else 0
                prior_high = max(closes[-26:-6])
                breakout = closes[-1] >= prior_high * 0.995
                # Several weeks of compression, with fresh participation near the range ceiling.
                if range_pct <= 35 and position_in_range >= 0.70 and volume_ratio >= 1.5 and breakout:
                    found.append((volume_ratio, range_pct, item, closes[-1], position_in_range))
            except Exception as exc:
                log.warning("Akümülasyon %s skipped: %s", item["symbol"], exc)
        found.sort(key=lambda x: (x[0], x[4]), reverse=True)
        if not found:
            return "Akümülasyon taraması: Haftalık sıkışma, üst banda yakınlık ve hacim artışı koşullarını birlikte sağlayan coin bulunamadı."
        lines = ["🧱 GENCAY AKÜMÜLASYON RADARI", "Yaklaşık 30 günlük 4S yapı · sıkışma + hacim artışı + üst bant teyidi", ""]
        for i, (vr, rng, item, price, pos) in enumerate(found[:12], 1):
            lines.append(f"{i}. {item['symbol'].replace('_USDT','')} | Hacim artışı: {vr:.2f}x | 30G bant: %{rng:.1f} | Bant konumu: %{pos*100:.0f} | Fiyat: {price:.8g} | 24S hacim: {item['turnover']:,.0f}$")
        lines.append("\nBunlar LONG hazırlık adaylarıdır; kırılımın kapanışla teyidi olmadan pump garantisi veya giriş sinyali değildir.")
        return "\n".join(lines)

    def analyze_position(self, command, args):
        side = "LONG" if command == "/analizlong" else "SHORT"
        if len(args) < 2:
            return f"Kullanım: {command} MON_USDT 0.085"
        symbol = self._symbol(args[0])
        entry = self._number(args[1])
        if not symbol or entry <= 0:
            return f"Kullanım: {command} MON_USDT 0.085"
        candles_1h = self.scanner.exchange.analysis_klines(symbol, "Min60", 150)
        candles_15m = self.scanner.exchange.analysis_klines(symbol, "Min15", 100)
        try:
            candles_4h = self.scanner.exchange.analysis_klines(symbol, "Hour4", 240)
        except Exception:
            candles_4h = []
        result = evaluate(symbol, candles_1h, {}, confirm_candles=candles_15m)
        if result is None:
            return f"{symbol}: Pozisyon değerlendirmesi için yeterli kapanmış mum verisi yok."
        closed_15m = candles_15m[:-1]
        current = float(closed_15m[-1]["close"]) if closed_15m else result["price"]
        p = analyze_open_position(result, side, entry, candles_4h, current)
        stop = p["stop"]
        support = p.get("support")
        resistance = p.get("resistance")
        if side == "LONG":
            dangerous = p["pnl_pct"] < 0 or "Zayıflama" in p["momentum"]
            critical = support["price"] if support else stop
            action = ("Pozisyon baskı altında. Fiyat kritik desteğin altında 1S kapanış yaparsa LONG senaryosu bozulur."
                      if dangerous else "LONG yapısı şimdilik korunuyor; stopu aşağı gevşetme, yalnızca yukarı taşı.")
            stop_advice = "Stopu" + (f" {stop:.8g} seviyesine yaklaştırmayı değerlendir." if stop > entry else f" {stop:.8g} seviyesinin üzerine taşımak için teyit bekle.")
            danger_word = "⚠️ DİKKAT" if dangerous else "✅ ŞİMDİLİK KORUNUYOR"
        else:
            dangerous = p["pnl_pct"] < 0 or "Zayıflama" in p["momentum"]
            critical = resistance["price"] if resistance else stop
            action = ("Pozisyon baskı altında. Fiyat kritik direncin üzerinde 1S kapanış yaparsa SHORT senaryosu bozulur."
                      if dangerous else "SHORT yapısı şimdilik korunuyor; stopu yukarı gevşetme, yalnızca aşağı taşı.")
            stop_advice = "Stopu" + (f" {stop:.8g} seviyesine yaklaştırmayı değerlendir." if stop < entry else f" {stop:.8g} seviyesinin altına taşımak için teyit bekle.")
            danger_word = "⚠️ DİKKAT" if dangerous else "✅ ŞİMDİLİK KORUNUYOR"
        if p.get("ema200_break_confirmed") and p.get("runner_stop"):
            runner = float(p["runner_stop"])
            stop = min(stop, runner) if side == "SHORT" else max(stop, runner)
            stop_advice = f"4S EMA200 kırılımı kapanışla teyitli. Kalan pozisyon için iz süren stop: {stop:.8g}."
        elif p.get("ema200_4h") is not None:
            stop_advice += f" | 4S EMA200: {p['ema200_4h']:.8g}; kapanış teyidi bekleniyor."
        else:
            stop_advice += " | 4S EMA200 için 200 kapanmış MEXC mumu henüz yok."
        target_lines = "\n".join(f"• {x['price']:.8g}" for x in p["targets"][:3]) or "• Yakın doğrulanmış hedef yok."
        return (
            f"📍 {symbol.replace('_','')} — {side} POZİSYON KONTROLÜ\n"
            f"{danger_word}\n"
            f"Senin girişin: {entry:.8g} | Son fiyat: {current:.8g}\n"
            f"Açık sonuç: %{p['pnl_pct']:+.2f} (kaldıraç ve komisyon hariç)\n\n"
            f"KRİTİK SEVİYE: {critical:.8g}\n{action}\n\n"
            f"Önerilen takip stopu: {stop:.8g}\n{stop_advice}\n"
            f"Stopu zararı büyütecek yönde uzaklaştırma.\n\n"
            f"Yakın hedefler:\n{target_lines}\n\n"
            "Bu değerlendirme mevcut mum kapanışlarına dayanır; otomatik emir vermez."
        )

    def handle(self, message):
        if not self.authorized(message):
            return
        text = (message.get("text") or "").strip()
        if not text.startswith("/"):
            return
        command, *parts = text.split()
        command = command.split("@")[0].lower()
        chat = message.get("chat", {})
        if str(chat.get("id")) != config.CHAT_ID:
            return
        topic_id = message.get("message_thread_id")
        args = parts
        try:
            if command in ("/analizlong", "/analizshort"):
                answer = self.analyze_position(command, args)
            elif command == "/performans":
                answer = self.scanner.performance.performance_report()
            elif command == "/rsimap":
                answer = self.build_rsi_map()
            elif command == "/tepeavcisi":
                answer = self.build_top_hunter()
            elif command == "/akumulasyon":
                answer = self.build_accumulation()
            else:
                return
            self.bot.send(answer, topic_id)
        except Exception as exc:
            log.exception("Telegram command failed: %s", command)
            try:
                self.bot.send(f"⚠️ {command} analizi tamamlanamadı: {type(exc).__name__}", topic_id)
            except Exception:
                pass
