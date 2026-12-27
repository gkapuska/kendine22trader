"""Durable paper-signal ledger backed by Neon/PostgreSQL."""
import json
import logging
import os
from datetime import datetime, timezone

log = logging.getLogger(__name__)

class PerformanceStore:
    def __init__(self):
        self.database_url = os.getenv("DATABASE_URL", "").strip()
        self.enabled = bool(self.database_url)
        self._psycopg = None

    def initialize(self):
        if not self.enabled:
            log.warning("DATABASE_URL yok; kalıcı performans kaydı devre dışı.")
            return False
        try:
            import psycopg
            self._psycopg = psycopg
            with psycopg.connect(self.database_url, connect_timeout=8) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
            log.info("Neon PostgreSQL bağlantısı doğrulandı.")
            return True
        except Exception:
            log.exception("Neon bağlantısı kurulamadı; tarama mevcut şekilde devam edecek.")
            self.enabled = False
            return False

    def _connect(self):
        if not self.enabled or self._psycopg is None:
            return None
        return self._psycopg.connect(self.database_url, connect_timeout=8)

    def record_signal(self, *, symbol, side, strategy, timeframe, entry, stop, target,
                      rsi_value=None, volume_value=None, snapshot=None, source_key=None):
        if not self.enabled:
            return None
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """INSERT INTO signals
                        (symbol,direction,strategy,timeframe,signal_price,stop_loss,take_profit,
                         rsi,volume_value,market_snapshot,source_signal_key)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)
                        ON CONFLICT (source_signal_key) DO NOTHING RETURNING id""",
                        (symbol, side, strategy, timeframe, entry, stop, target, rsi_value,
                         volume_value, json.dumps(snapshot or {}, default=str), source_key)
                    )
                    row = cur.fetchone()
                    return row[0] if row else None
        except Exception:
            log.exception("Sinyal veritabanına kaydedilemedi: %s %s", symbol, side)
            return None

    def count_today_signals(self):
        """Count today's persisted signals in UTC to enforce a durable daily cap."""
        if not self.enabled:
            return 0
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT COUNT(*) FROM signals WHERE created_at >= date_trunc('day', now() AT TIME ZONE 'Europe/Istanbul') AT TIME ZONE 'Europe/Istanbul'")
                    row = cur.fetchone()
                    return int(row[0] or 0)
        except Exception:
            log.exception("Günlük sinyal sayısı okunamadı.")
            # Fail closed: if the durable cap cannot be checked, do not send new trades.
            return 10**9

    def open_symbols(self):
        """Return every symbol with an unresolved paper signal."""
        if not self.enabled:
            return []
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT DISTINCT symbol FROM signals WHERE status='OPEN'")
                    return [row[0] for row in cur.fetchall()]
        except Exception:
            log.exception("Açık sinyal sembolleri okunamadı.")
            return []

    def evaluate_open_signals(self, candle_map):
        """Resolve against completed OHLC candles; if TP and SL hit in one candle, assume SL first."""
        if not self.enabled or not candle_map:
            return 0
        resolved = 0
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """SELECT id,symbol,direction,signal_price,stop_loss,take_profit
                           FROM signals WHERE status='OPEN' AND stop_loss IS NOT NULL
                           AND take_profit IS NOT NULL"""
                    )
                    rows = cur.fetchall()
                    for sid, symbol, side, entry, stop, target in rows:
                        candle = candle_map.get(symbol)
                        if not candle:
                            continue
                        high, low = float(candle["high"]), float(candle["low"])
                        stop_hit = low <= float(stop) if side == "LONG" else high >= float(stop)
                        target_hit = high >= float(target) if side == "LONG" else low <= float(target)
                        if not stop_hit and not target_hit:
                            continue
                        # Conservative ordering when a candle touches both barriers.
                        is_win = target_hit and not stop_hit
                        exit_price = float(stop if stop_hit else target)
                        gross = ((exit_price / float(entry)) - 1) * 100
                        if side == "SHORT":
                            gross = ((float(entry) / exit_price) - 1) * 100
                        fee = float(os.getenv("PAPER_ROUND_TRIP_FEE_PCT", "0.10"))
                        slip = float(os.getenv("PAPER_ROUND_TRIP_SLIPPAGE_PCT", "0.05"))
                        net = gross - fee - slip
                        outcome = "WIN" if is_win and net > 0 else "LOSS" if not is_win or net < 0 else "BREAKEVEN"
                        status = "WIN" if outcome == "WIN" else "LOSS"
                        cur.execute(
                            """UPDATE signals SET status=%s,closed_at=now() WHERE id=%s AND status='OPEN'""",
                            (status, sid)
                        )
                        cur.execute(
                            """INSERT INTO signal_results
                            (signal_id,exit_price,gross_return_pct,fees_pct,slippage_pct,net_return_pct,outcome)
                            VALUES (%s,%s,%s,%s,%s,%s,%s)
                            ON CONFLICT (signal_id) DO NOTHING""",
                            (sid, exit_price, gross, fee, slip, net, outcome)
                        )
                        resolved += 1
            return resolved
        except Exception:
            log.exception("Açık sinyallerin sonuç kontrolü başarısız.")
            return resolved

    def performance_report(self):
        if not self.enabled:
            return "⚠️ Kalıcı kayıt bağlantısı hazır değil; DATABASE_URL/Neon bağlantısını kontrol edin."
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """SELECT COUNT(*),
                           COUNT(*) FILTER (WHERE status='OPEN'),
                           COUNT(*) FILTER (WHERE status='WIN'),
                           COUNT(*) FILTER (WHERE status='LOSS')
                           FROM signals"""
                    )
                    total, opened, wins, losses = cur.fetchone()
                    cur.execute(
                        """SELECT COALESCE(SUM(net_return_pct),0),
                           COALESCE(AVG(net_return_pct),0)
                           FROM signal_results"""
                    )
                    net_sum, net_avg = cur.fetchone()
                    closed = wins + losses
                    rate = (wins / closed * 100) if closed else 0
                    cur.execute(
                        """SELECT strategy, COUNT(*) FILTER (WHERE status='WIN'),
                           COUNT(*) FILTER (WHERE status='LOSS'),
                           COUNT(*) FILTER (WHERE status='OPEN')
                           FROM signals GROUP BY strategy ORDER BY strategy"""
                    )
                    strategies = cur.fetchall()
            lines = [
                "📊 GENCAY — KALICI PERFORMANS",
                f"Toplam kayıt: {total} | Açık: {opened}",
                f"Tamamlanan: {closed} | Kazanan: {wins} | Kaybeden: {losses}",
                f"Başarı oranı: %{rate:.1f}" if closed else "Başarı oranı: Henüz ölçülemedi (tamamlanmış sinyal yok)",
                f"Net toplam getiri: %{float(net_sum):+.2f} | İşlem başı ortalama: %{float(net_avg):+.2f}",
                "",
                "Motor:"
            ]
            if strategies:
                for name, sw, sl, so in strategies:
                    n = sw + sl
                    sr = sw / n * 100 if n else 0
                    lines.append(f"• {name}: {sw}K/{sl}Z/{so} açık | başarı %{sr:.1f}" if n else f"• {name}: henüz tamamlanmış sonuç yok ({so} açık)")
            else:
                lines.append("Henüz sinyal kaydı yok.")
            lines.append("\nNot: Bu sanal sinyal performansıdır; gerçek emir/kâr değildir.")
            return "\n".join(lines)
        except Exception:
            log.exception("Performans raporu okunamadı.")
            return "⚠️ Performans veritabanı okunamadı; hata loglandı."
