import threading
from app import config
from app.scanner import is_crypto_contract
from app.analysis.scoring import evaluate, analyze_open_position
from app.analysis.indicators import rsi
from app.analysis.volume_breakout import evaluate_volume_breakout

HELP = """📡 KENDİNE22 TRADER — KOMUTLAR
/analiz BTC_USDT\n/zipanaliz BTC — ZIP hacim/kırılım stratejisi\n/analizshort MON_USDT 0.085\n/analizlong MON USDT 0.085
/radar — yüksek skorlu adaylar
/long — LONG adayları
/short — SHORT adayları
/rsi — RSI haritası\n/map ve /rsimap — RSI haritası (eski adlar)
/hacim — hacim radar özeti\n/24syukselen — 24 saat en çok yükselenler\n/24sdusen — 24 saat en çok düşenler\n/durum — bot durumu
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

    @staticmethod
    def _rsi_cell(value):
        if value is None: return '  —  '
        if value < 30: return f'🟥{value:4.0f}'
        if value < 40: return f'🟧{value:4.0f}'
        if value < 60: return f'⬜{value:4.0f}'
        if value < 70: return f'🟩{value:4.0f}'
        return f'🟦{value:4.0f}'

    def build_rsi_map(self):
        tickers = self.scanner.exchange.tickers()
        ranked = []
        for ticker in tickers:
            symbol = ticker.get('symbol', '')
            if not symbol.endswith('_USDT'): continue
            try:
                change = float(ticker.get('riseFallRate') or 0)
                if abs(change) <= 1: change *= 100
                turnover = float(ticker.get('amount24') or ticker.get('amount') or 0)
            except (TypeError, ValueError): continue
            if turnover >= 500_000: ranked.append((abs(change), symbol, change))
        ranked.sort(reverse=True)
        rows = []
        for _, symbol, change in ranked[:15]:
            try:
                values = []
                for timeframe in ('Min15', 'Min60', 'Hour4'):
                    candles = self.scanner.exchange.analysis_klines(symbol, timeframe, 80)
                    values.append(rsi([float(c['close']) for c in candles], 14))
                rows.append((symbol.replace('_USDT', ''), change, *values))
            except Exception as exc:
                import logging
                logging.getLogger(__name__).warning('RSI map %s skipped: %s', symbol, exc)
        if not rows: return '⚠️ RSI haritası oluşturulamadı. MEXC Futures mum verisi alınamadı.'
        rows.sort(key=lambda row: abs(row[1]), reverse=True)
        provider = getattr(self.scanner.exchange, "provider", "yedek veri")
        lines = [f'🗺 USDT PERPETUAL · RSI HEATMAP ({provider})', 'Hareketli ve likit ilk 15 sözleşme · canlı tarama', 'COIN       15DK    1S      4S', '──────────────────────────']
        for symbol, change, r15, r1h, r4h in rows:
            lines.append(f'{symbol[:8].ljust(8)} {self._rsi_cell(r15)}  {self._rsi_cell(r1h)}  {self._rsi_cell(r4h)}')
        lines.extend(['──────────────────────────', '🟥 0–29 aşırı satım  🟧 30–39 zayıf', '⬜ 40–59 nötr  🟩 60–69 güçlü  🟦 70–100 aşırı alım', 'RSI tek başına al/sat sinyali değildir. RSI(14), 15dk / 1s / 4s.'])
        return '\n'.join(lines)
    def build_24h_movers(self, descending=False):
        tickers = self.scanner.exchange.tickers()
        ranked = []
        for ticker in tickers:
            symbol = ticker.get("symbol", "")
            if not is_crypto_contract(symbol):
                continue
            try:
                move = float(ticker.get("riseFallRate") or 0)
                if abs(move) <= 1:
                    move *= 100
                turnover = float(ticker.get("amount24") or ticker.get("amount") or 0)
                price = float(ticker.get("lastPrice") or ticker.get("last") or 0)
            except (TypeError, ValueError):
                continue
            if turnover < 500_000 or price <= 0 or abs(move) > 100:
                continue
            ranked.append((move, turnover, price, symbol))
        ranked.sort(key=lambda row: row[0], reverse=not descending)
        selected = ranked[:10]
        if not selected:
            return "⚠️ 24 saatlik hareket listesi için yeterli likiditede veri bulunamadı."
        provider = getattr(self.scanner.exchange, "provider", "piyasa verisi")
        title = "📈 SON 24 SAAT EN ÇOK YÜKSELEN 10" if not descending else "📉 SON 24 SAAT EN ÇOK DÜŞEN 10"
        lines = [f"{title} · {provider}", "Minimum 24S işlem hacmi: 500.000 USDT", ""]
        for index, (move, turnover, price, symbol) in enumerate(selected, 1):
            lines.append(
                f"{index}. {symbol.replace('_USDT', '')}  {move:+.2f}%"
                f" | Fiyat: {price:.8g} | Hacim: {turnover:,.0f}$"
            )
        lines.append("\nNot: 24S değişim ve hacim borsa ticker verisidir; tek başına al/sat sinyali değildir.")
        return "\n".join(lines)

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
            elif command == "/performans":
                answer = self.scanner.performance.performance_report()
            elif command in ("/analizshort", "/analizlong"):
                side = "SHORT" if command == "/analizshort" else "LONG"
                parts = args[0].upper().replace("/", "_").replace(".P", "").split() if args else []
                if len(parts) == 2:
                    symbol_part, entry_part = parts
                elif len(parts) == 3 and parts[1] == "USDT":
                    symbol_part, entry_part = parts[0] + "_USDT", parts[2]
                else:
                    symbol_part, entry_part = "", ""
                try:
                    entry = float(entry_part.replace(",", "."))
                except (TypeError, ValueError):
                    entry = 0
                raw = symbol_part.replace("-", "_")
                if raw.endswith("USDT") and not raw.endswith("_USDT"):
                    raw = raw[:-4] + "_USDT"
                elif raw and not raw.endswith("_USDT"):
                    raw += "_USDT"
                if not raw or entry <= 0:
                    answer = f"Kullanım: {command} MON_USDT 0.085"
                else:
                    candles_1h = self.scanner.exchange.analysis_klines(raw, "Min60", 150)
                    candles_15m = self.scanner.exchange.analysis_klines(raw, "Min15", 100)
                    try:
                        candles_4h = self.scanner.exchange.analysis_klines(raw, "Hour4", 120)
                    except Exception:
                        candles_4h = []
                    result = evaluate(raw, candles_1h, {}, confirm_candles=candles_15m)
                    if result is None:
                        answer = f"⚠️ {raw}: yeterli 1H mum verisi yok; pozisyon analizi üretmedim."
                    else:
                        closed_15m = candles_15m[:-1]
                        current = float(closed_15m[-1]["close"]) if closed_15m else result["price"]
                        position = analyze_open_position(result, side, entry, candles_4h, current)
                        targets = position["targets"]
                        target_text = "\n".join(
                            f"TP{i}: {x['price']:.8g} ({x['label']}, {x['r_multiple']:.1f}R)"
                            if x["r_multiple"] is not None else f"TP{i}: {x['price']:.8g} ({x['label']})"
                            for i, x in enumerate(targets, 1)
                        ) or "Aşağı/yukarı yönde doğrulanmış yeni pivot hedefi bulunamadı."
                        pnl_label = "Açık kâr" if position["pnl_pct"] >= 0 else "Açık zarar"
                        stop_label = "Stop seviyesi"
                        if position["stop_vs_entry_pct"] > 0:
                            stop_context = f"Girişe göre %{position['stop_vs_entry_pct']:.2f} kârı koruyacak tarafta"
                        elif position["stop_vs_entry_pct"] < 0:
                            stop_context = f"Girişe göre %{abs(position['stop_vs_entry_pct']):.2f} risk tarafında"
                        else:
                            stop_context = "Giriş fiyatı civarında"
                        provider = getattr(self.scanner.exchange, "analysis_provider", "veri kaynağı bilinmiyor")
                        support_text = (f"{position['support']['price']:.8g} ({position['support']['label']})"
                                        if position["support"] else "bulunamadı")
                        answer = (
                            f"📍 {raw} — AÇIK {side} POZİSYON ANALİZİ\n"
                            f"Giriş: {entry:.8g} | Son 15m kapanışı: {current:.8g} USDT\n"
                            f"{pnl_label}: %{position['pnl_pct']:+.2f} (kaldıraç/komisyon hariç)\n"
                            f"Momentum: {position['momentum']}\n"
                            f"RSI 1H: {position['rsi']:.1f} | 1H değişim: {position['change_1h']:+.2f}% | Hacim: {position['volume_ratio']:.2f}x\n\n"
                            f"{stop_label}: {position['stop']:.8g}\n{stop_context}\n\n"
                            f"Yapısal hedefler:\n{target_text}\n\n"
                            f"Yakın destek: {support_text}\n"
                        )
                        if side == "SHORT":
                            breakdown = position.get("breakdown_support")
                            next_support = position.get("next_support")
                            breakdown_text = (f"{breakdown['price']:.8g} ({breakdown['label']})"
                                              if breakdown else "yakın aşağı destek verisi bulunamadı")
                            next_support_text = (f"{next_support['price']:.8g} ({next_support['label']})"
                                                 if next_support else "veride daha aşağı doğrulanmış destek yok")
                            answer += (
                                f"Aşağı kırılım eşiği: {breakdown_text}\n"
                                f"Bu seviyenin altında 1H mum kapanışı gelirse düşüşün devamı teyit kazanır.\n"
                                f"Sonraki aşağı destek: {next_support_text}\n"
                            )
                        # Append resistance and data provenance without bloating the response.
                        resistance_text = (f"{position['resistance']['price']:.8g} ({position['resistance']['label']})"
                                           if position["resistance"] else "bulunamadı")
                        answer += (
                            f"Yakın direnç: {resistance_text}\n"
                            f"Veri: {provider} | 1H yapı + 15m son kapanış + 4H pivot\n"
                            "Stop/hedef seviyeleri teknik senaryodur; borsaya emir göndermez. Fiyat boşluğunda hedef uydurulmaz."
                        )
            elif command == "/zipanaliz":
                if not args:
                    answer = "Kullanım: /zipanaliz BTC veya /zipanaliz BTC_USDT"
                else:
                    raw = args[0].upper().strip().replace(".P", "").replace("/", "_")
                    if raw.endswith("USDT") and not raw.endswith("_USDT"):
                        raw = raw[:-4] + "_USDT"
                    elif not raw.endswith("_USDT"):
                        raw += "_USDT"
                    candles = self.scanner.exchange.analysis_klines(raw, "Min60", 150)
                    # Exclude the still-forming hourly candle.
                    result = evaluate_volume_breakout(candles[:-1])
                    if result is None:
                        answer = f"⚠️ {raw}: ZIP stratejisi için yeterli/geçerli kapanmış 1H mum yok."
                    elif result.get("side"):
                        answer = (
                            f"📡 ZIP STRATEJİSİ — {raw} {result['side']}\n"
                            f"Tür: {result['kind']}\n"
                            f"Referans giriş: {result['entry']:.8g}\n"
                            f"Stop: {result['stop']:.8g} (%{result['risk_pct']:.2f} risk mesafesi)\n"
                            f"TP1: {result['tp1']:.8g} (1.5R)\n"
                            f"TP2: {result['tp2']:.8g} (3R)\n"
                            f"Kanal: {result['channel_low']:.8g} – {result['channel_high']:.8g} "
                            f"(%{result['channel_width_pct']:.2f})\n"
                            f"Hacim: {result['volume_ratio']:.2f}x | Akış baskısı proxy: "
                            f"{result['pressure_proxy']:+.2f}\n"
                            "Not: Bu analiz sinyaldir; borsaya emir göndermez. Akış değeri gerçek CVD değildir."
                        )
                    elif result.get("watch_kind"):
                        answer = (
                            f"👀 ZIP İZLEME — {raw}\n{result['watch_kind']} / "
                            f"{result['watch_side']} odaklı\n"
                            f"Kanal: {result['channel_low']:.8g} – {result['channel_high']:.8g}\n"
                            f"Hacim: {result['volume_ratio']:.2f}x | Akış baskısı proxy: "
                            f"{result['pressure_proxy']:+.2f}\n"
                            "Bu bir giriş sinyali değildir; kırılım beklenmelidir."
                        )
                    else:
                        reason = result.get("rejected_reason", "Kırılım ve hacim teyidi yok.")
                        answer = (
                            f"ℹ️ {raw}: ZIP stratejisine göre teyitli giriş yok.\n{reason}\n"
                            f"Hacim: {result['volume_ratio']:.2f}x | Kanal genişliği: "
                            f"%{result['channel_width_pct']:.2f}"
                        )
            elif command == "/analiz":

                if not args:
                    answer = "Kullanım: /analiz MON_USDT"
                else:
                    raw = args[0].upper().strip().replace(".P", "").replace("/", "_")
                    if raw.endswith("USDT") and not raw.endswith("_USDT"):
                        raw = raw[:-4] + "_USDT"
                    elif not raw.endswith("_USDT"):
                        raw += "_USDT"
                    candles_1h = self.scanner.exchange.analysis_klines(raw, "Min60", 150)
                    candles_15m = self.scanner.exchange.analysis_klines(raw, "Min15", 100)
                    result = evaluate(raw, candles_1h, {}, confirm_candles=candles_15m)
                    if result is None:
                        answer = f"⚠️ {raw} için en az 106 tamamlanmış 1 saatlik mum gerekli. Sağlanan: {max(0, len(candles_1h)-1)}"
                    else:
                        support = result["levels"]["support"]
                        resistance = result["levels"]["resistance"]
                        sup = f"{support['price']:.8g} ({support['label']})" if support else "yok"
                        res = f"{resistance['price']:.8g} ({resistance['label']})" if resistance else "yok"
                        provider = getattr(self.scanner.exchange, "analysis_provider", "veri kaynağı bilinmiyor")
                        short_state = "✅ Teknik koşullar sağlandı" if result["short_valid"] else "⛔ Şu an teyitli SHORT koşulları tamam değil"
                        long_state = "✅ Teknik koşullar sağlandı" if result["long_valid"] else "⛔ LONG koşulları tamam değil"
                        reasons = "\n".join("• " + x for x in result["short_reasons"]) or "• Güçlü negatif momentum bileşeni henüz oluşmadı"
                        missing_short = "\n".join("• " + x for x in result["short_diagnostics"]) or "• Eksik teyit yok"
                        missing_long = "\n".join("• " + x for x in result["long_diagnostics"]) or "• Eksik teyit yok"
                        if result["rsi"] < 30 and result["volume_ratio"] < 1:
                            position_read = "Düşüş aşırı satıma yaklaşmış ve hacim zayıf: yeni SHORT kovalamak riskli; bu tek başına mevcut SHORT'u kapat sinyali değildir."
                        elif result["short_valid"]:
                            position_read = "Trend ve tetikleyiciler SHORT yönünde uyumlu; yine de pozisyon riski giriş ve kaldıraçla değerlendirilmelidir."
                        else:
                            position_read = "Mevcut veriler yeni SHORT için tam teyit vermiyor; trendin bozulup bozulmadığı ayrıca izlenmeli."
                        answer = (
                            f"📊 {raw} — ÇOKLU ANALİZ\n"
                            f"Veri: {provider} | 1H: {len(candles_1h)-1} kapanmış mum | 15m: {len(candles_15m)-1} mum\n"
                            f"Son fiyat: {result['price']:.8g} USDT\n"
                            f"RSI(14) 1H: {result['rsi']:.1f} | Hacim oranı: {result['volume_ratio']:.2f}x\n"
                            f"1H değişim: {result['change_1h']:+.2f}% | 24H: {result['change_24h']:+.2f}%\n"
                            f"SHORT skoru: {result['short_score']}/100 — {short_state}\n"
                            f"LONG skoru: {result['long_score']}/100 — {long_state}\n\n"
                            f"SHORT olumlu bulgular:\n{reasons}\n\n"
                            f"SHORT eksik teyitler:\n{missing_short}\n\n"
                            f"LONG eksik teyitler:\n{missing_long}\n\n"
                            f"Pozisyon yorumu: {position_read}\n\n"
                            f"Yakın destek: {sup}\nYakın direnç: {res}\n"
                            f"SHORT teknik stop tahmini: {result['short_sl']:.8g} | hedef tahmini: {result['short_tp']:.8g}\n\n"
                            "Skor başarı olasılığı değildir. Stop/hedef teknik tahmindir; açık pozisyon giriş fiyatını bilmez."
                        )
            elif command in ("/rsi", "/map", "/rsimap"):
                answer = self.build_rsi_map()
            elif command == "/24syukselen":
                answer = self.build_24h_movers(descending=False)
            elif command == "/24sdusen":
                answer = self.build_24h_movers(descending=True)
            elif command in ("/radar", "/long", "/short", "/hacim"):
                side = "LONG" if command == "/long" else "SHORT" if command == "/short" else None
                label = ("LONG taraması" if side == "LONG" else "SHORT taraması" if side == "SHORT" else "Hacim radar taraması" if command == "/hacim" else "Genel radar taraması")
                def run_requested_scan():
                    try:
                        summary = self.scanner.scan_once(side_filter=side)
                        self.bot.send(f"🔎 {label} tamamlandı\n{summary}\n\nSinyaller ilgili LONG/SHORT topic'lerine yönlendirilir.", topic_id)
                    except Exception as exc:
                        self.bot.send(f"⚠️ {label} başarısız: {exc}", topic_id)
                threading.Thread(target=run_requested_scan, daemon=True).start()
                answer = f"⏳ {label} başlatıldı. Tarama bitince sonuç bu konuya gönderilecek."
            else:
                answer = "Bilinmeyen komut. /yardim"
            self.bot.send(answer, topic_id)
        except Exception as exc:
            # Avoid recursive error-send loops if Telegram rejects the message.
            try:
                self.bot.send(f"⚠️ Komut işlenemedi: {exc}", topic_id)
            except Exception:
                pass
