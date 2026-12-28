"""Breakout -> retest -> continuation radar for MEXC Futures.

Persists watch phases in Neon so a Render restart does not erase setup context.
Only closed 15m candles are used. Signals are paper records; no orders are placed.
"""
import logging
import time
from datetime import datetime, timezone

from app import config
from app.utils.state import allowed_signal

log = logging.getLogger(__name__)

MAX_SYMBOLS_PER_CYCLE = 80
ALWAYS_MOVERS_PER_CYCLE = 15
MIN_TURNOVER_USDT = config.MIN_TURNOVER_USDT
MAX_PAPER_SIGNALS_PER_DAY = 3
BREAKOUT_VOLUME_RATIO = 1.6
CONFIRM_VOLUME_RATIO = 1.25
RETEST_TOLERANCE = 0.007
INVALIDATION_TOLERANCE = 0.01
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


def _num(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def classify_retest_candle(state, candle, volume_ratio):
    """Return (event, updated_state) for a single new CLOSED 15m candle."""
    side = state["side"]
    level = float(state["level"])
    close = _num(candle.get("close"))
    high = _num(candle.get("high"))
    low = _num(candle.get("low"))
    opened = _num(candle.get("open"))
    if min(close, high, low, opened) <= 0:
        return None, state

    if state["phase"] == "BREAKOUT":
        if side == "LONG":
            if close < level * (1 - INVALIDATION_TOLERANCE):
                return "INVALIDATED", state
            touched = low <= level * (1 + RETEST_TOLERANCE)
            held = close >= level * (1 - RETEST_TOLERANCE) and close > opened
            if touched and held:
                updated = dict(state, phase="RETEST", retest_extreme=low,
                               retest_trigger=high)
                return "RETEST_CONFIRMED", updated
        else:
            if close > level * (1 + INVALIDATION_TOLERANCE):
                return "INVALIDATED", state
            touched = high >= level * (1 - RETEST_TOLERANCE)
            held = close <= level * (1 + RETEST_TOLERANCE) and close < opened
            if touched and held:
                updated = dict(state, phase="RETEST", retest_extreme=high,
                               retest_trigger=low)
                return "RETEST_CONFIRMED", updated
        return None, state

    if state["phase"] == "RETEST":
        trigger = float(state["retest_trigger"])
        extreme = float(state["retest_extreme"])
        if side == "LONG":
            if close < level * (1 - INVALIDATION_TOLERANCE):
                return "INVALIDATED", state
            if close > trigger and close > opened and volume_ratio >= CONFIRM_VOLUME_RATIO:
                return "CONFIRMED", dict(state, retest_extreme=min(extreme, low))
            return None, dict(state, retest_extreme=min(extreme, low))
        if close > level * (1 + INVALIDATION_TOLERANCE):
            return "INVALIDATED", state
        if close < trigger and close < opened and volume_ratio >= CONFIRM_VOLUME_RATIO:
            return "CONFIRMED", dict(state, retest_extreme=max(extreme, high))
        return None, dict(state, retest_extreme=max(extreme, high))
    return None, state


class RetestRadar:
    def __init__(self, scanner):
        self.scanner = scanner
        self.store = scanner.performance
        self.db_ready = False

    def _connect(self):
        return self.store._connect()

    def initialize(self):
        if not self.store.enabled:
            log.warning("Retest radarı kapalı: kalıcı Neon kaydı bulunamadı.")
            return False
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute("""
                        CREATE TABLE IF NOT EXISTS gencay_retest_watch (
                            symbol TEXT NOT NULL,
                            side TEXT NOT NULL,
                            phase TEXT NOT NULL,
                            level DOUBLE PRECISION NOT NULL,
                            retest_extreme DOUBLE PRECISION,
                            retest_trigger DOUBLE PRECISION,
                            breakout_time BIGINT NOT NULL,
                            last_candle_time BIGINT NOT NULL,
                            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                            PRIMARY KEY (symbol, side)
                        )
                    """)
            self.db_ready = True
            log.info("Retest radarı Neon durum tablosu hazır.")
            return True
        except Exception:
            log.exception("Retest radarı Neon tablosu oluşturulamadı; motor devre dışı.")
            return False

    def _states(self):
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("""SELECT symbol,side,phase,level,retest_extreme,
                    retest_trigger,breakout_time,last_candle_time
                    FROM gencay_retest_watch""")
                rows = cur.fetchall()
        return {
            (r[0], r[1]): {"symbol": r[0], "side": r[1], "phase": r[2],
                           "level": float(r[3]), "retest_extreme": r[4],
                           "retest_trigger": r[5], "breakout_time": int(r[6]),
                           "last_candle_time": int(r[7])}
            for r in rows
        }

    def _save(self, state):
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("""INSERT INTO gencay_retest_watch
                    (symbol,side,phase,level,retest_extreme,retest_trigger,
                     breakout_time,last_candle_time,updated_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,now())
                    ON CONFLICT (symbol,side) DO UPDATE SET
                    phase=EXCLUDED.phase, level=EXCLUDED.level,
                    retest_extreme=EXCLUDED.retest_extreme,
                    retest_trigger=EXCLUDED.retest_trigger,
                    breakout_time=EXCLUDED.breakout_time,
                    last_candle_time=EXCLUDED.last_candle_time,updated_at=now()""",
                    (state["symbol"], state["side"], state["phase"], state["level"],
                     state.get("retest_extreme"), state.get("retest_trigger"),
                     state["breakout_time"], state["last_candle_time"]))

    def _delete(self, symbol, side):
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM gencay_retest_watch WHERE symbol=%s AND side=%s",
                            (symbol, side))

    def _daily_count(self):
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("""SELECT COUNT(*) FROM signals
                    WHERE strategy='gencay_retest_v1'
                    AND created_at >= (date_trunc('day', now() AT TIME ZONE 'Europe/Istanbul')
                                       AT TIME ZONE 'Europe/Istanbul')""")
                return int(cur.fetchone()[0] or 0)

    @staticmethod
    def _volume_ratio(rows):
        volumes = [_num(x.get("vol") or x.get("amount")) for x in rows]
        baseline = sum(volumes[-21:-1]) / 20 if len(volumes) >= 21 else 0
        return volumes[-1] / baseline if baseline > 0 else 0

    def _new_breakout(self, symbol, rows, candle_time, turnover_24h):
        if len(rows) < 35:
            return None
        last = rows[-1]
        close, opened = _num(last.get("close")), _num(last.get("open"))
        high, low = _num(last.get("high")), _num(last.get("low"))
        if min(close, opened, high, low) <= 0:
            return None
        volume_ratio = self._volume_ratio(rows)
        resistance = max(_num(x.get("high")) for x in rows[-21:-1])
        support = min(_num(x.get("low")) for x in rows[-21:-1])
        if resistance <= 0 or support <= 0:
            return None
        side = None
        level = None
        if close > resistance * 1.001 and close > opened and volume_ratio >= BREAKOUT_VOLUME_RATIO:
            side, level = "LONG", resistance
        elif close < support * 0.999 and close < opened and volume_ratio >= BREAKOUT_VOLUME_RATIO:
            side, level = "SHORT", support
        if not side:
            return None
        return {"symbol": symbol, "side": side, "phase": "BREAKOUT",
                "level": level, "retest_extreme": None, "retest_trigger": None,
                "breakout_time": candle_time, "last_candle_time": candle_time,
                "volume_ratio": volume_ratio, "turnover_24h_usdt": turnover_24h}

    def _paper_signal(self, state, candle, volume_ratio):
        side = state["side"]
        entry = _num(candle.get("close"))
        extreme = float(state["retest_extreme"])
        if side == "LONG":
            stop = min(extreme, float(state["level"]) * 0.992)
            risk = (entry - stop) / entry * 100 if entry else 0
            target = entry + 2 * (entry - stop)
        else:
            stop = max(extreme, float(state["level"]) * 1.008)
            risk = (stop - entry) / entry * 100 if entry else 0
            target = entry - 2 * (stop - entry)
        if entry <= 0 or stop <= 0 or target <= 0 or not 0.35 <= risk <= 3.0:
            log.info("Retest adayı risk filtresinden geçti: %s %s risk=%.3f%%",
                     state["symbol"], side, risk)
            return False
        if self._daily_count() >= MAX_PAPER_SIGNALS_PER_DAY:
            log.info("Retest günlük sanal sinyal limiti dolu; aday bekletiliyor.")
            return False
        symbol = state["symbol"]
        key = f"gencay_retest:{symbol}:{side}"
        if not allowed_signal(key, price=entry):
            return False
        signal_id = self.store.record_signal(
            symbol=symbol, side=side, strategy="gencay_retest_v1", timeframe="15m",
            entry=entry, stop=stop, target=target,
            volume_value=volume_ratio,
            snapshot={"breakout_level": state["level"], "retest_extreme": extreme,
                      "confirmation_volume_ratio": volume_ratio, "paper": True},
            source_key=f"gencay_retest_v1:{symbol}:{side}:{state['breakout_time']}"
        )
        if not signal_id:
            log.warning("Retest sinyali kalıcı kaydedilemedi/tekrarlandı: %s %s", symbol, side)
            return False
        message = (
            f"🎯 GENCAY RETEST SANAL {side} — {symbol.replace('_','')}\n"
            f"Giriş: {entry:.8g} | Stop: {stop:.8g} | Hedef: {target:.8g}\n"
            f"Kırılım seviyesi: {state['level']:.8g} | Retest sonrası hacim: {volume_ratio:.2f}x\n"
            f"Risk mesafesi: %{risk:.2f} | Planlanan getiri/risk: 2:1\n\n"
            "Sanal takip kaydı açıldı; gerçek emir gönderilmedi."
        )
        topic = config.LONG_TOPIC_ID if side == "LONG" else config.SHORT_TOPIC_ID
        try:
            self.scanner.bot.send(message, topic)
        except Exception:
            log.exception("Retest sanal sinyal Telegram gönderilemedi: %s %s", symbol, side)
        return True

    def run(self):
        if not self.db_ready and not self.initialize():
            return {"scanned": 0, "watching": 0, "retests": 0, "signals": 0}
        tickers = []
        raw_tickers = self.scanner.exchange.tickers()
        for ticker in raw_tickers:
            symbol = str(ticker.get("symbol") or "")
            price = _num(ticker.get("lastPrice") or ticker.get("last"))
            turnover = _num(ticker.get("amount24"))
            move = _num(ticker.get("riseFallRate"))
            if abs(move) <= 1:
                move *= 100
            if is_crypto_contract(symbol) and price > 0 and turnover >= MIN_TURNOVER_USDT:
                tickers.append((turnover, abs(move), symbol))
        tickers.sort(key=lambda x: (x[0], x[1]), reverse=True)
        if tickers:
            cycle = int(time.time() // (max(300, config.SCAN_INTERVAL_MINUTES * 60)))
            start = (cycle * MAX_SYMBOLS_PER_CYCLE) % len(tickers)
            selected = [tickers[(start + i) % len(tickers)]
                        for i in range(min(MAX_SYMBOLS_PER_CYCLE, len(tickers)))]
            selected_names = {x[2] for x in selected}
            for item in sorted(tickers, key=lambda x: x[1], reverse=True):
                if item[2] not in selected_names:
                    selected.append(item)
                    selected_names.add(item[2])
                if len(selected) >= MAX_SYMBOLS_PER_CYCLE + ALWAYS_MOVERS_PER_CYCLE:
                    break
        else:
            selected = []

        states = self._states()
        active = {(s, d): v for (s, d), v in states.items()}
        # Keep watching a valid breakout even if turnover/momentum temporarily
        # falls below the admission threshold for brand-new candidates.
        selected_symbols = {item[2] for item in selected}
        ticker_by_symbol = {str(t.get("symbol") or ""): t for t in raw_tickers}
        for watch_symbol, _side in states:
            if watch_symbol in selected_symbols or not is_crypto_contract(watch_symbol):
                continue
            ticker = ticker_by_symbol.get(watch_symbol)
            if not ticker:
                continue
            watch_turnover = _num(ticker.get("amount24"))
            watch_move = _num(ticker.get("riseFallRate"))
            if abs(watch_move) <= 1:
                watch_move *= 100
            selected.append((watch_turnover, abs(watch_move), watch_symbol))
            selected_symbols.add(watch_symbol)
        scanned = retests = signals = 0
        for turnover, move, symbol in selected:
            try:
                candles = self.scanner.exchange.analysis_klines(symbol, "Min15", 80)
                rows = candles[:-1] if candles else []
                if len(rows) < 35:
                    continue
                last = rows[-1]
                candle_time = int(_num(last.get("time")))
                if candle_time <= 0:
                    continue
                scanned += 1
                volume_ratio = self._volume_ratio(rows)
                matching = [active.get((symbol, side)) for side in ("LONG", "SHORT")]
                state = next((x for x in matching if x), None)
                if state:
                    # Expire stale setups after 24 closed 15m candles (six hours).
                    if candle_time - state["breakout_time"] > 24 * 900:
                        self._delete(symbol, state["side"])
                        active.pop((symbol, state["side"]), None)
                        continue
                    if candle_time <= state["last_candle_time"]:
                        continue
                    event, updated = classify_retest_candle(state, last, volume_ratio)
                    if event == "INVALIDATED":
                        log.info("Retest iptal: %s %s seviye %.8g", symbol, state["side"], state["level"])
                        self._delete(symbol, state["side"])
                        active.pop((symbol, state["side"]), None)
                    elif event == "RETEST_CONFIRMED":
                        updated["last_candle_time"] = candle_time
                        self._save(updated)
                        active[(symbol, state["side"])] = updated
                        retests += 1
                        topic = config.LONG_TOPIC_ID if state["side"] == "LONG" else config.SHORT_TOPIC_ID
                        self.scanner.bot.send(
                            f"🧭 GENCAY RETEST HAZIRLIK — {symbol.replace('_','')} {state['side']}\n"
                            f"Kırılım seviyesi: {state['level']:.8g} | Retest aralığı korundu.\n"
                            "Şimdi retest mumunun tepe/dip seviyesinin hacimle aşılması bekleniyor; henüz sinyal değil.",
                            topic,
                        )
                    elif event == "CONFIRMED":
                        updated["last_candle_time"] = candle_time
                        if self._paper_signal(updated, last, volume_ratio):
                            signals += 1
                            self._delete(symbol, state["side"])
                            active.pop((symbol, state["side"]), None)
                        else:
                            updated["last_candle_time"] = candle_time
                            self._save(updated)
                    elif updated != state:
                        updated["last_candle_time"] = candle_time
                        self._save(updated)
                        active[(symbol, state["side"])] = updated
                    else:
                        updated["last_candle_time"] = candle_time
                        self._save(updated)
                        active[(symbol, state["side"])] = updated
                else:
                    candidate = self._new_breakout(symbol, rows, candle_time, turnover)
                    if candidate:
                        self._save(candidate)
                        active[(symbol, candidate["side"])] = candidate
                        topic = config.LONG_TOPIC_ID if candidate["side"] == "LONG" else config.SHORT_TOPIC_ID
                        self.scanner.bot.send(
                            f"👀 GENCAY KIRILIM İZLEME — {symbol.replace('_','')} {candidate['side']}\n"
                            f"Seviye: {candidate['level']:.8g} | 24S işlem hacmi: {candidate['turnover_24h_usdt']:,.0f} USDT\n"
                            f"15dk mum hacmi: {candidate['volume_ratio']:.2f}x\n"
                            "Kırılım görüldü; giriş yok. Retest ve devam teyidi bekleniyor.",
                            topic,
                        )
            except Exception as exc:
                log.warning("Retest radarı %s atlandı: %s", symbol, exc)
        log.info("Retest radarı: %s coin tarandı, %s retest hazır, %s sanal sinyal.",
                 scanned, retests, signals)
        return {"scanned": scanned, "watching": len(active), "retests": retests, "signals": signals}


def run_retest_radar(scanner):
    radar = getattr(scanner, "retest_radar", None)
    if radar is None:
        radar = RetestRadar(scanner)
        scanner.retest_radar = radar
    return radar.run()
