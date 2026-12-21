from app import config
from app.analysis.scoring import evaluate

HELP = """📡 KENDİNE22 TRADER — KOMUTLAR
/analiz BTC_USDT veya BTCUSDT.P
/radar — yüksek skorlu adaylar
/long — LONG adayları
/short — SHORT adayları
/rsimap — izlenen coinlerin RSI özeti
/hacim — hacim radar özeti
/durum — bot durumu
/yardim — komut listesi

Tarama zaman dilimi: 1H. Sinyaller teknik tarama çıktısıdır; kâr garantisi değildir."""

class Commands:
    def __init__(self, bot, scanner):
        self.bot, self.scanner = bot, scanner

    def authorized(self, message):
        user = message.get("from", {})
        uid = str(user.get("id", ""))
        if config.ALLOWED_USER_IDS:
            return uid in config.ALLOWED_USER_IDS
        return config.OPEN_TO_GROUP_MEMBERS

    def handle(self, message):
        if not self.authorized(message):
            return
        text = (message.get("text") or "").strip()
        if not text.startswith("/"):
            return
        command, *args = text.split(maxsplit=1)
        command = command.split("@")[0].lower()
        chat = message.get("chat", {})
        if str(chat.get("id")) != config.CHAT_ID:
            return
        # Reply in the same forum topic the command came from. Do not assume
        # that a configured topic ID exists; send to the chat if no topic.
        topic_id = message.get("message_thread_id")
        try:
            if command in ("/yardim", "/help", "/start"):
                answer = HELP
            elif command == "/durum":
                answer = (
                    f"✅ Bot çalışıyor.\nTarama aralığı: {config.SCAN_INTERVAL_MINUTES} dk"
                    f"\nMaksimum coin: {config.MAX_COINS}"
                    f"\nOtomatik sinyal: {'Açık' if config.AUTO_SIGNALS_ENABLED else 'Kapalı'}"
                )
            elif command == "/analiz":
                if not args:
                    answer = "Kullanım: /analiz BTC_USDT"
                else:
                    symbol = args[0].upper().replace(".P", "").replace("USDT", "_USDT")
                    if not symbol.endswith("_USDT"):
                        symbol += "_USDT"
                    candles = self.scanner.exchange.klines(symbol, "Min60", 80)
                    result = evaluate(symbol, candles, {})
                    answer = self.scanner.format_signal(result, "LONG") if result else "Yeterli mum verisi yok."
                    if result:
                        answer += f"\n\nSHORT teknik skoru: {result['short_score']}/100"
            elif command in ("/radar", "/long", "/short", "/hacim", "/rsimap"):
                answer = "Radar taraması başlatıldı. Sonuçlar uygun LONG/SHORT topic'lerine gönderilir."
            else:
                answer = "Bilinmeyen komut. /yardim"
            self.bot.send(answer, topic_id)
        except Exception as exc:
            # Avoid recursive error-send loops if Telegram rejects the message.
            try:
                self.bot.send(f"⚠️ Komut işlenemedi: {exc}", topic_id)
            except Exception:
                pass
