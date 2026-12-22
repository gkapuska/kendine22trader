import time, logging
from app import config
from app.exchange.mexc_client import MexcClient
from app.analysis.scoring import evaluate
from app.analysis.accumulation import detect_accumulation
from app.utils.state import allowed_signal

log = logging.getLogger(__name__)
SCAN_TIMEFRAME = "1H"
MIN_SIGNAL_SCORE = 70
MAX_SIGNALS_PER_SCAN = 3
MAX_EARLY_ALERTS_PER_SCAN = 2
SCAN_UNIVERSE_LIMIT = min(config.MAX_COINS, 60)
MIN_TURNOVER_USDT = max(300_000, config.MIN_TURNOVER_USDT * 0.15)
MAX_TURNOVER_USDT = 35_000_000
MEGACAP_SYMBOLS = {
    "BTC_USDT", "ETH_USDT", "SOL_USDT", "DOGE_USDT", "XRP_USDT",
    "BNB_USDT", "TRX_USDT", "ADA_USDT", "LTC_USDT", "BCH_USDT",
    "LINK_USDT", "AVAX_USDT", "DOT_USDT", "TON_USDT", "SUI_USDT",
    "HYPE_USDT", "XLM_USDT", "ETC_USDT", "UNI_USDT", "NEAR_USDT",
}


class Scanner:
    def __init__(self, bot):
        self.bot = bot
        self.exchange = MexcClient()

    def _universe(self, tickers):
        eligible = []
        for ticker in tickers:
            symbol = ticker.get("symbol", "")
            if not symbol.endswith("_USDT") or symbol in MEGACAP_SYMBOLS:
                continue
            try:
                turnover = float(ticker.get("amount24") or ticker.get("amount") or 0)
                move = float(ticker.get("riseFallRate") or 0)
                if abs(move) <= 1:
                    move *= 100
            except (TypeError, ValueError):
                continue
            if not (MIN_TURNOVER_USDT <= turnover <= MAX_TURNOVER_USDT):
                continue
            if abs(move) > 18:
                continue
            eligible.append({"symbol": symbol, "turnover": turnover, "move": move, "move_abs": abs(move)})
        # Favor smaller/mid-cap contracts and controlled moves; raw turnover is not the ranking target.
        eligible.sort(key=lambda x: (
            0 if 1.5 <= x["move_abs"] <= 12 else 1,
            0 if 750_000 <= x["turnover"] <= 12_000_000 else 1,
            abs(x["move_abs"] - 5.5),
            abs(x["turnover"] - 3_000_000),
        ))
        return [(x["move_abs"], x["turnover"], x["symbol"], x["move"]) for x in eligible[:SCAN_UNIVERSE_LIMIT]]
    def scan_once(self, side_filter=None):
        tickers = self.exchange.tickers()
        candidates = self._universe(tickers)
        log.info("Altcoin potansiyel tarama evreni: %s coin (mega-cap hariç, kontrollü hareket + orta ölçekli hacim).", len(candidates))

        signals = []
        early_alerts = []
        analyzed = 0
        for daily_move, turnover, symbol, _ in candidates:
            try:
                candles_1h = self.exchange.analysis_klines(symbol, "Min60", 150)
                accumulation = detect_accumulation(candles_1h)
                if accumulation:
                    early_alerts.append((accumulation["score"], symbol, accumulation))
                if side_filter == "ACCUMULATION":
                    analyzed += 1
                    time.sleep(0.2)
                    continue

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
            time.sleep(0.2)

        early_alerts.sort(key=lambda item: item[0], reverse=True)
        early_sent = 0
        if side_filter in (None, "ACCUMULATION"):
            for score, symbol, setup in early_alerts:
                if early_sent >= MAX_EARLY_ALERTS_PER_SCAN:
                    break
                clean = symbol.replace("_", "")
                if not allowed_signal(f"A:{clean}", price=setup["price"], atr=setup["price"] * 0.025):
                    continue
                reasons = "\n".join("• " + x for x in setup["reasons"])
                rsi_text = f"{setup['rsi']:.1f}" if setup["rsi"] is not None else "veri yok"
                message = (
                    f"🟡 ERKEN UYARI — AKÜMÜLASYON ADAYI {clean}\n"
                    f"Ön hazırlık skoru: {score}/100 (başarı olasılığı değildir)\n"
                    f"Fiyat: {setup['price']:.8g} USDT | İzlenen taban: {setup['support']:.8g}\n"
                    f"24 saatlik bant: %{setup['range_pct']:.1f} | Hacim ivmesi: {setup['volume_trend']:.2f}x\n"
                    f"RSI 1H: {rsi_text}\n\n"
                    f"Bulgu: \n{reasons}\n\n"
                    "Bu bir LONG emri/sinyali değildir. İzleme adayıdır; direnç üstü 1H kapanış ve hacim teyidi beklenmelidir."
                )
                try:
                    self.bot.send(message, config.LONG_TOPIC_ID)
                    early_sent += 1
                    time.sleep(2)
                except Exception as exc:
                    log.warning("%s erken uyarısı Telegram'a gönderilemedi: %s", symbol, exc)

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
                    sent += 1
                    time.sleep(3.2)
                except Exception as exc:
                    log.warning("%s %s Telegram'a gönderilemedi: %s", symbol, side, exc)
        summary = (
            f"Veri kaynağı: {self.exchange.provider or 'bilinmiyor'}\n"
            f"İncelenen: {analyzed}/{len(candidates)} sözleşme\n"
            f"Akümülasyon adayı: {len(early_alerts)} (gönderilen {early_sent})\n"
            f"Teyitli aday: {len(signals)} (gönderilen {sent})"
        )
        log.info("Tarama tamamlandı: %s erken aday, %s teyitli aday, %s sinyal.", len(early_alerts), len(signals), sent)
        return summary

    @staticmethod
    def _level_text(level):
        if not level:
            return "Bulunamadı"
        return f"{level['price']:.8g} ({level['label']})"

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
            f"⬆️ Üst likidite/direnç adayları: {above}\n"
            f"⬇️ Alt likidite/destek adayları: {below}\n"
            f"Yakın destek: {Scanner._level_text(levels['support'])}\n"
            f"Yakın direnç: {Scanner._level_text(levels['resistance'])}\n\n"
            f"Teyitler:\n{reason_text}\n\n"
            "Sinyal koşulları: 1H trend + 20 mum kırılımı + hacim + 15m teyit. "
            "Likidite seviyeleri teknik tahmindir; gerçek tasfiye emirleri değildir."
        )
