import logging
import time
import requests
from app.config import REQUEST_TIMEOUT_SECONDS

log = logging.getLogger(__name__)
BYBIT_BASE = "https://api.bybit.com"
BINANCE_BASE = "https://fapi.binance.com"
MEXC_BASE = "https://contract.mexc.com"


class MexcError(RuntimeError):
    pass


class MexcClient:
    """Public perpetual-futures data; Bybit -> Binance -> MEXC fallback."""

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "TG2027-Trader/1.2"})
        self.provider = None
        self._contracts_cache = None
        self._contracts_cache_at = 0

    def _json(self, base, path, params=None):
        try:
            response = self.session.get(
                base + path, params=params, timeout=REQUEST_TIMEOUT_SECONDS
            )
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            detail = f"HTTP {status}" if status else type(exc).__name__
            raise MexcError(f"{base.split('//')[-1]} yanıt vermedi ({detail})") from exc

    def _bybit_result(self, path, params):
        payload = self._json(BYBIT_BASE, path, params)
        if payload.get("retCode") != 0:
            raise MexcError(f"Bybit API hata kodu: {payload.get('retCode')}")
        return payload.get("result", {})

    def _bybit_tickers(self):
        data = self._bybit_result("/v5/market/tickers", {"category": "linear"}).get("list", [])
        rows = []
        for item in data:
            symbol = str(item.get("symbol", ""))
            if not symbol.endswith("USDT"):
                continue
            rows.append({
                "symbol": symbol[:-4] + "_USDT",
                "amount24": float(item.get("turnover24h") or 0),
                "lastPrice": float(item.get("lastPrice") or 0),
                "riseFallRate": float(item.get("price24hPcnt") or 0),
            })
        if not rows:
            raise MexcError("Bybit USDT perpetual ticker listesi boş.")
        return rows

    def _binance_tickers(self):
        data = self._json(BINANCE_BASE, "/fapi/v1/ticker/24hr")
        if not isinstance(data, list):
            raise MexcError("Binance ticker formatı geçersiz.")
        rows = []
        for item in data:
            symbol = str(item.get("symbol", ""))
            if symbol.endswith("USDT"):
                rows.append({
                    "symbol": symbol[:-4] + "_USDT",
                    "amount24": float(item.get("quoteVolume") or 0),
                    "lastPrice": float(item.get("lastPrice") or 0),
                    "riseFallRate": float(item.get("priceChangePercent") or 0) / 100,
                })
        if not rows:
            raise MexcError("Binance USDT perpetual ticker listesi boş.")
        return rows

    def _mexc_tickers(self):
        payload = self._json(MEXC_BASE, "/api/v1/contract/ticker")
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list) or not data:
            raise MexcError("MEXC Futures ticker verisi boş veya hatalı.")
        return data

    def _mexc_contract_universe(self):
        # MEXC's contract metadata is the source of truth for eligible symbols.
        if self._contracts_cache and time.time() - self._contracts_cache_at < 900:
            return self._contracts_cache
        payload = self._json(MEXC_BASE, "/api/v1/contract/detail/country")
        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, dict):
            data = [data]
        if not isinstance(data, list) or not data:
            raise MexcError("MEXC Futures kontrat listesi alınamadı; güvenli modda tarama durduruldu.")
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
        providers = (
            ("MEXC Futures", self._mexc_tickers),
            ("Bybit Linear", self._bybit_tickers),
            ("Binance USD-M Futures", self._binance_tickers),
        )
        errors = []
        for name, fetch in providers:
            try:
                rows = [row for row in fetch() if row.get("symbol") in universe]
                if not rows:
                    raise MexcError(f"{name} verisi MEXC Futures listesiyle eşleşmedi.")
                self.provider = name
                log.info("Piyasa veri kaynağı: %s (%s sembol)", name, len(rows))
                return rows
            except MexcError as exc:
                errors.append(str(exc))
                log.warning("%s ticker alınamadı: %s", name, exc)
        raise MexcError("Hiçbir piyasa kaynağı çalışmadı: " + "; ".join(errors))

    def _bybit_klines(self, symbol, interval, limit):
        pair = symbol.replace("_", "").replace(".P", "")
        intervals = {"Min1": "1", "Min5": "5", "Min15": "15", "Min30": "30",
                     "Min60": "60", "Hour4": "240"}
        data = self._bybit_result("/v5/market/kline", {
            "category": "linear", "symbol": pair,
            "interval": intervals.get(interval, interval),
            "limit": min(max(int(limit), 1), 1000),
        }).get("list", [])
        if not data:
            raise MexcError(f"{pair} Bybit mum listesi boş.")
        # Bybit returns newest-first; scoring expects oldest-first.
        return [{
            "time": int(row[0]) // 1000,
            "open": float(row[1]), "high": float(row[2]),
            "low": float(row[3]), "close": float(row[4]),
            "vol": float(row[5]), "amount": float(row[6]),
        } for row in reversed(data)]

    def _binance_klines(self, symbol, interval, limit):
        pair = symbol.replace("_", "").replace(".P", "")
        intervals = {"Min1": "1m", "Min5": "5m", "Min15": "15m",
                     "Min30": "30m", "Min60": "1h", "Hour4": "4h"}
        data = self._json(BINANCE_BASE, "/fapi/v1/klines", {
            "symbol": pair, "interval": intervals.get(interval, interval),
            "limit": min(max(int(limit), 1), 1500),
        })
        if not isinstance(data, list) or not data:
            raise MexcError(f"{pair} Binance mum listesi boş.")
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
        providers = {
            "Bybit Linear": self._bybit_klines,
            "Binance USD-M Futures": self._binance_klines,
            "MEXC Futures": self._mexc_klines,
        }
        order = [self.provider] + [p for p in providers if p != self.provider]
        errors = []
        for name in order:
            try:
                rows = providers[name](symbol, interval, limit)
                self.provider = name
                return rows
            except MexcError as exc:
                errors.append(f"{name}: {exc}")
                log.warning("%s %s mum verisi alınamadı: %s", symbol, name, exc)
        raise MexcError(f"{symbol} için mum verisi alınamadı: " + "; ".join(errors))
