import requests
from app import config

class TelegramBot:
    def __init__(self):
        if not config.BOT_TOKEN:
            raise RuntimeError("TELEGRAM_BOT_TOKEN tanımlı değil.")
        self.base = f"https://api.telegram.org/bot{config.BOT_TOKEN}"
        self.offset = 0

    def send(self, text, topic_id=None):
        data = {"chat_id": config.CHAT_ID, "text": text, "disable_web_page_preview": True}
        if topic_id is not None:
            data["message_thread_id"] = topic_id
        r = requests.post(self.base + "/sendMessage", json=data, timeout=15)
        r.raise_for_status()
        result = r.json()
        if not result.get("ok"):
            raise RuntimeError(f"Telegram mesaj hatası: {result}")
        return result["result"]

    def updates(self):
        r = requests.get(self.base + "/getUpdates", params={
            "offset": self.offset, "timeout": 20,
            "allowed_updates": ["message"]
        }, timeout=25)
        r.raise_for_status()
        payload = r.json()
        if not payload.get("ok"):
            raise RuntimeError("Telegram getUpdates başarısız.")
        return payload.get("result", [])

    def poll(self, handler):
        for update in self.updates():
            self.offset = max(self.offset, update["update_id"] + 1)
            msg = update.get("message")
            if msg:
                handler(msg)
