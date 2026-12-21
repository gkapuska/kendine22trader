import time, logging
from app import config
from app.exchange.mexc_client import MexcClient
from app.analysis.scoring import evaluate
from app.utils.state import allowed_signal

log = logging.getLogger(__name__)
SCAN_TIMEFRAME = "1H"


class Scanner:
    def __init__(self, bot):
        self.bot = bot
        self.exchange = MexcClient()

    def scan_once(self):
        tickers = self.exchange.tickers()
        candidates = []
        for t in tickers:
            symbol = t.get("symbol", "")
            if not symbol.endswith("_USDT"):
                continue
            turnover = t.get("amount24")
            if turnover is None:
                turnover = t.get("amount")
            try:
                turnover = float(turnover or 0)
            except (TypeError, ValueError):
                turnover = 0
            if turnover >= config.MIN_TURNOVER_USDT:
                candidates.append((turnover, symbol))
        candidates.sort(reverse=True)
        candidates = candidates[:config.MAX_COINS]

        for _, symbol in candidates:
            try:
                candles = self.exchange.klines(symbol, "Min60", 60)
                result = evaluate(symbol, candles, {}, timeframe=SCAN_TIMEFRAME)
                if not result:
                    continue
                clean = symbol.replace("_", "")
                if config.AUTO_SIGNALS_ENABLED and result["long_score"] >= 75:
                    key = f"L:{clean}"
                    if allowed_signal(key):
                        self.bot.send(self.format_signal(result, "LONG"), config.LONG_TOPIC_ID)
                if config.AUTO_SIGNALS_ENABLED and result["short_score"] >= 75:
                    key = f"S:{clean}"
                    if allowed_signal(key):
                        self.bot.send(self.format_signal(result, "SHORT"), config.SHORT_TOPIC_ID)
            except Exception as exc:
                log.warning("%s taraması atlandı: %s", symbol, exc)
            time.sleep(0.12)

    @staticmethod
    def format_signal(r, side):
        score = r["long_score"] if side == "LONG" else r["short_score"]
        reasons = r["long_reasons"] if side == "LONG" else r["short_reasons"]
        reason_text = "\n".join("• " + x for x in reasons) or "Filtre koşulları sınırlı."
        period = r.get("rsi_period", 14)
        timeframe = r.get("timeframe", "Belirtilmedi")
        rsi_text = f"{r['rsi']:.1f}" if r["rsi"] is not None else "Veri yok"
        return (
            f"🔎 {side} RADAR — {r['symbol'].replace('_','')}\n"
            f"Teknik skor: {score}/100 (başarı olasılığı değildir)\n"
            f"Fiyat: {r['price']:.8g}\n"
            f"RSI({period}) [{timeframe}]: {rsi_text}\n"
            f"Analiz zaman dilimi: {timeframe}\n"
            f"1s değişim: {r['change_1h']:+.2f}% | 24s değişim: {r['change_24h']:+.2f}%\n"
            f"Hacim / 20 mum ort.: {r['volume_ratio']:.2f}x\n"
            f"Teknik gerekçeler:\n{reason_text}\n\n"
            "Bilgi amaçlı teknik taramadır; emir açmaz ve yatırım tavsiyesi değildir."
        )
