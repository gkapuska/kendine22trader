import logging
import requests
from app import config

log = logging.getLogger(__name__)


class TelegramPollingConflict(RuntimeError):
    pass


class TelegramBot:
    def __init__(self):
        if not config.BOT_TOKEN:
            raise RuntimeError("TELEGRAM_BOT_TOKEN tanımlı değil.")
        self.base = f"https://api.telegram.org/bot{config.BOT_TOKEN}"
        self.offset = 0
        self.session = requests.Session()

    def _request(self, method, *, json=None, params=None, timeout=20):
        try:
            if json is not None:
                response = self.session.post(
                    self.base + "/" + method, json=json, params=params, timeout=timeout
                )
            else:
                response = self.session.get(
                    self.base + "/" + method, params=params, timeout=timeout
                )
        except requests.RequestException as exc:
            # Telegram URLs contain the bot token; never log or expose them.
            raise RuntimeError(f"Telegram bağlantı hatası: {type(exc).__name__}") from exc
        try:
            payload = response.json()
        except ValueError as exc:
            raise RuntimeError(
                f"Telegram geçersiz yanıt döndürdü (HTTP {response.status_code})."
            ) from exc
        if not response.ok or not payload.get("ok"):
            description = str(payload.get("description", "Bilinmeyen Telegram API hatası"))
            log.error("Telegram API hatası: HTTP %s — %s", response.status_code, description)
            if method == "getUpdates" and response.status_code == 409 and "other getUpdates request" in description:
                raise TelegramPollingConflict(description)
            raise RuntimeError(
                f"Telegram API hatası (HTTP {response.status_code}): {description}"
            )
        return payload.get("result")

    def set_commands(self):
        commands = [
            {"command": "radar", "description": "Genel sinyal taraması"},
            {"command": "long", "description": "LONG fırsat taraması"},
            {"command": "short", "description": "SHORT fırsat taraması"},
            {"command": "analiz", "description": "Coin teknik analizi"},
            {"command": "zipanaliz", "description": "ZIP hacim/kırılım stratejisi"},
            {"command": "analizlong", "description": "Açık LONG pozisyon analizi"},
            {"command": "analizshort", "description": "Açık SHORT pozisyon analizi"},
            {"command": "rsi", "description": "RSI haritası"},
            {"command": "map", "description": "RSI haritası (eski komut)"},
            {"command": "rsimap", "description": "RSI haritası (eski komut) "},
            {"command": "hacim", "description": "Hacim radar özeti"},
            {"command": "24syukselen", "description": "24 saat en çok yükselenler"},
            {"command": "24sdusen", "description": "24 saat en çok düşenler"},
            {"command": "durum", "description": "Bot durumu"},
            {"command": "performans", "description": "Kalıcı sinyal başarı raporu"},
            {"command": "yardim", "description": "Komut listesi"},
        ]
        return self._request("setMyCommands", json={"commands": commands}, timeout=15)

    def send(self, text, topic_id=None):
        data = {
            "chat_id": config.CHAT_ID,
            "text": str(text)[:4096],
            "disable_web_page_preview": True,
        }
        if topic_id is not None:
            data["message_thread_id"] = topic_id
        return self._request("sendMessage", json=data, timeout=15)

    def updates(self):
        return self._request("getUpdates", params={
            "offset": self.offset,
            "timeout": 20,
            "allowed_updates": '["message"]',
        }, timeout=25) or []

    def poll(self, handler):
        for update in self.updates():
            self.offset = max(self.offset, update["update_id"] + 1)
            message = update.get("message")
            if message:
                handler(message)
