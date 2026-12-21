import requests
from app.config import REQUEST_TIMEOUT_SECONDS

BASE = "https://contract.mexc.com"

class MexcError(RuntimeError):
    pass

class MexcClient:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "Kendine22Trader/1.0"})

    def _get(self, path, params=None):
        try:
            r = self.session.get(BASE + path, params=params, timeout=REQUEST_TIMEOUT_SECONDS)
            r.raise_for_status()
            payload = r.json()
        except (requests.RequestException, ValueError) as exc:
            raise MexcError(f"MEXC API isteği başarısız: {exc}") from exc
        if payload.get("success") is False:
            raise MexcError(f"MEXC API hata yanıtı: {payload.get('message', 'bilinmeyen hata')}")
        return payload.get("data")

    def tickers(self):
        data = self._get("/api/v1/contract/ticker")
        if not isinstance(data, list):
            raise MexcError("Ticker yanıtı beklenen formatta değil.")
        return data

    def klines(self, symbol, interval="Min60", limit=100):
        data = self._get(f"/api/v1/contract/kline/{symbol}", {
            "interval": interval, "limit": limit
        })
        if not isinstance(data, dict):
            raise MexcError(f"{symbol} mum verisi alınamadı.")
        # MEXC kline API commonly returns parallel arrays.
        keys = ("time", "open", "close", "high", "low", "vol", "amount")
        if not all(k in data for k in keys[:6]):
            raise MexcError(f"{symbol} mum verisi eksik.")
        rows = []
        n = min(len(data[k]) for k in keys[:6])
        for i in range(n):
            rows.append({
                "time": int(data["time"][i]),
                "open": float(data["open"][i]),
                "close": float(data["close"][i]),
                "high": float(data["high"][i]),
                "low": float(data["low"][i]),
                "vol": float(data["vol"][i]),
                "amount": float(data["amount"][i]) if "amount" in data else None,
            })
        return rows
