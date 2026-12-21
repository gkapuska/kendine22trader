import time, logging
from app import config
from app.exchange.mexc_client import MexcClient
from app.analysis.scoring import evaluate
from app.utils.state import allowed_signal

log = logging.getLogger(__name__)
SCAN_TIMEFRAME = "1H"
MIN_SIGNAL_SCORE = 80
MAX_SIGNALS_PER_SCAN = 5


class Scanner:
    def __init__(self, bot):
        self.bot = bot
        self.exchange = MexcClient()

    def scan_once(self):
        # Universe is always sourced from MEXC Futures contract metadata.
        tickers = self.exchange.tickers()
        candidates = []
        for t in tickers:
            symbol = t.get("symbol", "")
            if not symbol.endswith("_USDT"):
                continue
            try:
                turnover = float(t.get("amount24") or t.get("amount") or 0)
            except (TypeError, ValueError):
                turnover = 0
            if turnover >= config.MIN_TURNOVER_USDT:
                candidates.append((turnover, symbol))
        candidates.sort(reverse=True)
        candidates = candidates[:config.MAX_COINS]
        log.info("MEXC Futures evreninde %s likit coin taranacak.", len(candidates))

        signals = []
        for _, symbol in candidates:
            try:
                candles = self.exchange.klines(symbol, "Min60", 150)
                result = evaluate(symbol, candles, {}, timeframe=SCAN_TIMEFRAME)
                if not result:
                    continue
                if result["long_score"] >= MIN_SIGNAL_SCORE:
                    signals.append((result["long_score"], symbol, "LONG", result))
                if result["short_score"] >= MIN_SIGNAL_SCORE:
                    signals.append((result["short_score"], symbol, "SHORT", result))
            except Exception as exc:
                log.warning("%s taraması atlandı: %s", symbol, exc)
            time.sleep(0.12)

        # Send only the strongest few candidates; never flood the Telegram group.
        signals.sort(key=lambda item: item[0], reverse=True)
        sent = 0
        for score, symbol, side, result in signals:
            if sent >= MAX_SIGNALS_PER_SCAN:
                break
            clean = symbol.replace("_", "")
            if not allowed_signal(f"{side[0]}:{clean}"):
                continue
            topic = config.LONG_TOPIC_ID if side == "LONG" else config.SHORT_TOPIC_ID
            try:
                self.bot.send(self.format_signal(result, side), topic)
                sent += 1
                time.sleep(3.2)  # stay below Telegram group rate limits
            except Exception as exc:
                log.warning("%s %s Telegram'a gönderilemedi: %s", symbol, side, exc)
        log.info("Tarama tamamlandı: %s aday, %s sinyal gönderildi.", len(signals), sent)

    @staticmethod
    def _level_text(level):
        if not level:
            return "Hesaplanamadı"
        return f"{level['price']:.8g} ({level['label']})"

    @staticmethod
    def format_signal(r, side):
        is_long = side == "LONG"
        score = r["long_score"] if is_long else r["short_score"]
        reasons = r["long_reasons"] if is_long else r["short_reasons"]
        entry = r["long_entry"] if is_long else r["short_entry"]
        stop = r["long_sl"] if is_long else r["short_sl"]
        target = r["long_tp"] if is_long else r["short_tp"]
        levels = r["levels"]
        support = levels["support"]
        resistance = levels["resistance"]
        reason_text = "\\n".join("• " + x for x in reasons) or "Filtre koşulları sınırlı."
        rsi_text = f"{r['rsi']:.1f}" if r["rsi"] is not None else "Veri yok"
        above = " | ".join(f"{x['price']:.8g} {x['label']}" for x in levels["levels_above"][:2]) or "Yok"
        below = " | ".join(f"{x['price']:.8g} {x['label']}" for x in levels["levels_below"][:2]) or "Yok"
        return (
            f"🔎 {side} RADAR — {r['symbol'].replace('_','')}\\n"
            f"Teknik uyum skoru: {score}/100 (başarı olasılığı değildir)\\n"
            f"Fiyat / referans giriş: {entry:.8g}\\n"
            f"Zarar-kes: {stop:.8g} | İlk hedef: {target:.8g}\\n"
            f"RSI(14) [{r['timeframe']}]: {rsi_text} | Hacim: {r['volume_ratio']:.2f}x\\n"
            f"1s: {r['change_1h']:+.2f}% | 24s: {r['change_24h']:+.2f}%\\n\\n"
            f"⬆️ Üst likidite/direnç adayları: {above}\\n"
            f"⬇️ Alt likidite/destek adayları: {below}\\n"
            f"En yakın destek: {Scanner._level_text(support)}\\n"
            f"En yakın direnç: {Scanner._level_text(resistance)}\\n\\n"
            f"Teknik gerekçeler:\\n{reason_text}\\n\\n"
            "Not: Likidite alanları EMA/swing/OB tabanlı teknik tahmindir; "
            "borsanın gerçek tasfiye emirleri değildir. Emir açılmaz; kâr garantisi yoktur."
        )
