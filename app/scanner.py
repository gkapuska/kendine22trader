import time, logging
from app import config
from app.exchange.mexc_client import MexcClient
from app.analysis.scoring import evaluate
from app.utils.state import allowed_signal

log = logging.getLogger(__name__)
SCAN_TIMEFRAME = "1H"
MIN_SIGNAL_SCORE = 70
MAX_SIGNALS_PER_SCAN = 3
SCAN_UNIVERSE_LIMIT = min(config.MAX_COINS, 30)
MIN_TURNOVER_USDT = max(750_000, config.MIN_TURNOVER_USDT * 0.5)


class Scanner:
    def __init__(self, bot):
        self.bot = bot
        self.exchange = MexcClient()

    def scan_once(self, side_filter=None):
        # The eligible universe is MEXC Futures only. Other exchanges supply
        # fallback quotes/candles, never the list of eligible contracts.
        tickers = self.exchange.tickers()
        candidates = []
        for t in tickers:
            symbol = t.get("symbol", "")
            if not symbol.endswith("_USDT"):
                continue
            try:
                turnover = float(t.get("amount24") or t.get("amount") or 0)
                daily_change = float(t.get("riseFallRate") or 0)
                # Bybit fallback is a fraction; Binance fallback is already %.
                if abs(daily_change) <= 1:
                    daily_change *= 100
            except (TypeError, ValueError):
                continue
            if turnover < MIN_TURNOVER_USDT:
                continue
            # Rank by movement/volatility, not by turnover. Turnover is only
            # a minimum tradability filter so sleepy mega-caps don't dominate.
            candidates.append((abs(daily_change), turnover, symbol))
        candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
        candidates = candidates[:SCAN_UNIVERSE_LIMIT]
        log.info("MEXC Futures hareketlilik taraması: %s coin (hacim sıralaması kullanılmıyor).", len(candidates))

        signals = []
        analyzed = 0
        for daily_move, turnover, symbol in candidates:
            try:
                candles_1h = self.exchange.analysis_klines(symbol, "Min60", 150)
                candles_15m = self.exchange.analysis_klines(symbol, "Min15", 100)
                result = evaluate(symbol, candles_1h, {}, timeframe=SCAN_TIMEFRAME,
                                  confirm_candles=candles_15m)
                if not result:
                    continue
                analyzed += 1
                if side_filter in (None, "LONG") and result["long_valid"] and result["long_score"] >= MIN_SIGNAL_SCORE:
                    signals.append((result["long_score"], symbol, "LONG", result))
                if side_filter in (None, "SHORT") and result["short_valid"] and result["short_score"] >= MIN_SIGNAL_SCORE:
                    signals.append((result["short_score"], symbol, "SHORT", result))
            except Exception as exc:
                log.warning("%s taraması atlandı: %s", symbol, exc)
            time.sleep(0.5)

        signals.sort(key=lambda item: item[0], reverse=True)
        sent = 0
        for score, symbol, side, result in signals:
            if sent >= MAX_SIGNALS_PER_SCAN:
                break
            clean = symbol.replace("_", "")
            if not allowed_signal(f"{side[0]}:{clean}", price=result["price"], atr=result["atr"]):
                continue
            topic = config.LONG_TOPIC_ID if side == "LONG" else config.SHORT_TOPIC_ID
            try:
                self.bot.send(self.format_signal(result, side), topic)
                sent += 1
                time.sleep(3.2)
            except Exception as exc:
                log.warning("%s %s Telegram'a gönderilemedi: %s", symbol, side, exc)
        summary = f"Tarama kaynağı: {self.exchange.provider or 'bilinmiyor'}\\nİncelenen: {analyzed}/{len(candidates)} sözleşme\\nTeyitli aday: {len(signals)}\\nGönderilen sinyal: {sent}"
        log.info("Hareketlilik taraması tamamlandı: %s teyitli aday, %s sinyal gönderildi.", len(signals), sent)
        return summary

    @staticmethod
    def _level_text(level):
        if not level:
            return "Bulunamadı"
        return f"{level['price']:.8g} ({level['label']})"

    @staticmethod
    def format_signal(r, side):
        is_long = side == "LONG"
        score = r["long_score"] if is_long else r["short_score"]
        reasons = r["long_reasons"] if is_long else r["short_reasons"]
        entry = r["long_entry"] if is_long else r["short_entry"]
        stop = r["long_sl"] if is_long else r["short_sl"]
        trade = r["long_trade"] if is_long else r["short_trade"]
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
        support = levels["support"]
        resistance = levels["resistance"]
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
            f"⬆️ Üst likidite/direnç adayları: {above}\n"
            f"⬇️ Alt likidite/destek adayları: {below}\n"
            f"Yakın destek: {Scanner._level_text(support)}\n"
            f"Yakın direnç: {Scanner._level_text(resistance)}\n\n"
            f"Teyitler:\n{reason_text}\n\n"
            "Sinyal koşulları: 1H trend + 20 mum kırılımı + hacim + 15m teyit. "
            "Likidite seviyeleri teknik tahmindir; gerçek tasfiye emirleri değildir."
        )
