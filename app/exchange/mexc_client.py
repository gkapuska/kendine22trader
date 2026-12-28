import logging
import time
import requests
from app.config import REQUEST_TIMEOUT_SECONDS

log = logging.getLogger(__name__)
MEXC_BASE = "https://api.mexc.com"


class MexcError(RuntimeError):
    pass


class MexcClient:
    """MEXC Futures only. No cross-exchange market-data fallback."""

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "ASTRA-MEXC-Futures/2.0"})
        self.provider = "MEXC Futures"
        self.analysis_provider = "MEXC Futures"
        self._contracts_cache = None
        self._contracts_cache_at = 0
        self._contract_size_cache = {}
        self._last_request_at = 0.0
        self._blocked_until = 0.0

    def _json(self, path, params=None):
        now = time.monotonic()
        if now < self._blocked_until:
            raise MexcError("MEXC Futures geçici API koruma molasında; yalnızca MEXC yeniden denenecek.")
        elapsed = now - self._last_request_at
        if elapsed < 0.15:
            time.sleep(0.15 - elapsed)
        self._last_request_at = time.monotonic()
        try:
            response = self.session.get(
                MEXC_BASE + path, params=params, timeout=REQUEST_TIMEOUT_SECONDS
            )
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (418, 429, 403):
                pause = 120 if status in (418, 429) else 600
                self._blocked_until = time.monotonic() + pause
                log.error("MEXC Futures HTTP %s: %s saniye istek molası.", status, pause)
            detail = f"HTTP {status}" if status else type(exc).__name__
            raise MexcError(f"MEXC Futures yanıt vermedi ({detail})") from exc

    def _mexc_contract_universe(self):
        if self._contracts_cache and time.time() - self._contracts_cache_at < 900:
            return self._contracts_cache
        payload = self._json("/api/v1/contract/detail/country")
        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, dict):
            data = [data]
        if not isinstance(data, list) or not data:
            raise MexcError("MEXC Futures kontrat listesi alınamadı.")
        symbols = {
            str(row.get("symbol", "")) for row in data
            if isinstance(row, dict)
            and row.get("quoteCoin") == "USDT"
            and int(row.get("futureType", 0) or 0) == 1
            and int(row.get("state", 0) or 0) == 0
            and str(row.get("symbol", "")).endswith("_USDT")
        }
        if not symbols:
            raise MexcError("MEXC Futures USDT perpetual evreni boş.")
        self._contracts_cache = symbols
        self._contracts_cache_at = time.time()
        log.info("MEXC Futures sözleşme evreni doğrulandı: %s coin", len(symbols))
        return symbols

    def tickers(self):
        universe = self._mexc_contract_universe()
        payload = self._json("/api/v1/contract/ticker")
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list) or not data:
            raise MexcError("MEXC Futures ticker verisi boş veya hatalı.")
        rows = [
            row for row in data
            if isinstance(row, dict) and row.get("symbol") in universe
        ]
        if not rows:
            raise MexcError("MEXC ticker verisi aktif USDT perpetual evreniyle eşleşmedi.")
        self.provider = "MEXC Futures"
        log.info("Piyasa veri kaynağı: MEXC Futures (%s sembol)", len(rows))
        return rows

    def _mexc_klines(self, symbol, interval, limit):
        payload = self._json(
            f"/api/v1/contract/kline/{symbol}", {"interval": interval}
        )
        if not isinstance(payload, dict) or payload.get("success") is not True:
            raise MexcError(f"{symbol} MEXC mum isteği başarısız.")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise MexcError(f"{symbol} MEXC mum verisi eksik.")
        keys = ("time", "open", "close", "high", "low", "vol")
        if not all(isinstance(data.get(key), list) for key in keys):
            raise MexcError(f"{symbol} MEXC mum dizileri eksik.")
        count = min(len(data[key]) for key in keys)
        rows = []
        for i in range(count):
            try:
                row = {
                    "time": int(data["time"][i]),
                    "open": float(data["open"][i]),
                    "close": float(data["close"][i]),
                    "high": float(data["high"][i]),
                    "low": float(data["low"][i]),
                    "vol": float(data["vol"][i]),
                    "amount": float(data["amount"][i]) if isinstance(data.get("amount"), list) else None,
                }
            except (TypeError, ValueError, IndexError):
                continue
            if row["time"] > 0 and all(row[k] > 0 for k in ("open", "close", "high", "low")) and row["high"] >= row["low"]:
                rows.append(row)
        rows.sort(key=lambda row: row["time"])
        # New listings may legitimately have fewer than 105 hourly candles.
        minimum = min(int(limit), 55 if interval == "Min60" else 25)
        if len(rows) < minimum:
            raise MexcError(f"{symbol} MEXC mum verisi yetersiz: {len(rows)} sağlam kayıt (gereken {minimum}).")
        return rows[-int(limit):]

    def contract_size(self, symbol):
        """Return the base-asset size represented by one MEXC futures contract."""
        cached = self._contract_size_cache.get(symbol)
        if cached and time.time() - cached[1] < 3600:
            return cached[0]
        payload = self._json("/api/v1/contract/detail/country", {"symbol": symbol})
        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, list):
            data = next((row for row in data if row.get("symbol") == symbol), None)
        if not isinstance(data, dict) or data.get("symbol") != symbol:
            raise MexcError(f"{symbol} kontrat büyüklüğü alınamadı.")
        size = float(data.get("contractSize") or 0)
        if size <= 0:
            raise MexcError(f"{symbol} contractSize geçersiz.")
        self._contract_size_cache[symbol] = (size, time.time())
        return size

    def order_book(self, symbol, limit=30):
        """Return a timestamped live MEXC Futures order-book snapshot."""
        payload = self._json(f"/api/v1/contract/depth/{symbol}", {"limit": int(limit)})
        if not isinstance(payload, dict) or payload.get("success") is not True:
            raise MexcError(f"{symbol} MEXC emir defteri alınamadı.")
        data = payload.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("asks"), list) or not isinstance(data.get("bids"), list):
            raise MexcError(f"{symbol} MEXC emir defteri verisi eksik.")
        return data

    def analysis_klines(self, symbol, interval="Min60", limit=150):
        rows = self._mexc_klines(symbol, interval, limit)
        self.analysis_provider = "MEXC Futures"
        return rows

    def klines(self, symbol, interval="Min60", limit=100):
        rows = self._mexc_klines(symbol, interval, limit)
        self.provider = "MEXC Futures"
        return rows
