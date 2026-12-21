import logging
import requests
from app.config import REQUEST_TIMEOUT_SECONDS

log = logging.getLogger(__name__)
MEXC_BASE = "https://contract.mexc.com"
BINANCE_BASE = "https://fapi.binance.com"


class MexcError(RuntimeError):
    pass


class MexcClient:
    """Public futures market data with Binance USD-M primary and MEXC fallback."""

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "TG2027-Trader/1.1"})
        self.provider = None

    def _json(self, base, path, params=None):
        try:
            response = self.session.get(
                base + path, params=params, timeout=REQUEST_TIMEOUT_SECONDS
            )
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as exc:
            raise MexcError(
                f"Piyasa API isteği başarısız ({base.split('//')[-1]}): "
                f"{type(exc).__name__}"
            ) from exc

    def _binance_tickers(self):
        data = self._json(BINANCE_BASE, "/fapi/v1/ticker/24hr")
        if not isinstance(data, list):
            raise MexcError("Binance ticker yanıtı beklenen formatta değil.")
        rows = []
        for item in data:
            symbol = str(item.get("symbol", ""))
            if not symbol.endswith("USDT"):
                continue
            rows.append({
                "symbol": symbol[:-4] + "_USDT",
                "amount24": float(item.get("quoteVolume") or 0),
                "lastPrice": float(item.get("lastPrice") or 0),
                "riseFallRate": float(item.get("priceChangePercent") or 0) / 100,
            })
        if not rows:
            raise MexcError("Binance ticker yanıtında USDT perpetual verisi yok.")
        return rows

    def _mexc_tickers(self):
        data = self._json(MEXC_BASE, "/api/v1/contract/ticker")
        if not isinstance(data, list):
            raise MexcError("MEXC ticker yanıtı beklenen formatta değil.")
        return data

    def tickers(self):
        try:
            rows = self._binance_tickers()
            self.provider = "Binance USD-M Futures"
            log.info("Piyasa veri kaynağı: %s (%s sembol)", self.provider, len(rows))
            return rows
        except MexcError as primary_error:
            log.warning("Birincil piyasa kaynağı kullanılamadı: %s", primary_error)
        rows = self._mexc_tickers()
        self.provider = "MEXC Futures"
        log.info("Yedek piyasa veri kaynağı etkin: %s", self.provider)
        return rows

    def _binance_klines(self, symbol, interval, limit):
        pair = symbol.replace("_", "").replace(".P", "")
        interval_map = {
            "Min1": "1m", "Min5": "5m", "Min15": "15m",
            "Min30": "30m", "Min60": "1h", "Hour4": "4h",
        }
        data = self._json(BINANCE_BASE, "/fapi/v1/klines", {
            "symbol": pair,
            "interval": interval_map.get(interval, interval),
            "limit": min(max(int(limit), 1), 1500),
        })
        if not isinstance(data, list):
            raise MexcError(f"{pair} Binance mum yanıtı beklenen formatta değil.")
        return [{
            "time": int(row[0] / 1000), "open": float(row[1]),
            "high": float(row[2]), "low": float(row[3]),
            "close": float(row[4]), "vol": float(row[5]),
            "amount": float(row[7]),
        } for row in data]

    def _mexc_klines(self, symbol, interval, limit):
        data = self._json(MEXC_BASE, f"/api/v1/contract/kline/{symbol}", {
            "interval": interval, "limit": limit,
        })
        if not isinstance(data, dict):
            raise MexcError(f"{symbol} MEXC mum verisi alınamadı.")
        keys = ("time", "open", "close", "high", "low", "vol")
        if not all(key in data for key in keys):
            raise MexcError(f"{symbol} MEXC mum verisi eksik.")
        count = min(len(data[key]) for key in keys)
        return [{
            "time": int(data["time"][i]), "open": float(data["open"][i]),
            "close": float(data["close"][i]), "high": float(data["high"][i]),
            "low": float(data["low"][i]), "vol": float(data["vol"][i]),
            "amount": float(data["amount"][i]) if data.get("amount") else None,
        } for i in range(count)]

    def klines(self, symbol, interval="Min60", limit=100):
        if self.provider == "MEXC Futures":
            return self._mexc_klines(symbol, interval, limit)
        try:
            return self._binance_klines(symbol, interval, limit)
        except MexcError as primary_error:
            log.warning("%s Binance mum verisi alınamadı: %s", symbol, primary_error)
            return self._mexc_klines(symbol, interval, limit)
