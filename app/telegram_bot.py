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
        # Telegram keeps command menus per scope. Clear stale scoped menus first,
        # then install the same five active commands for the default and this chat.
        commands = [
            {"command": "analizlong", "description": "Açık LONG pozisyonunu ve stop riskini değerlendir"},
            {"command": "analizshort", "description": "Açık SHORT pozisyonunu ve stop riskini değerlendir"},
            {"command": "rsimap", "description": "Güçlü RSI momentum coinlerini göster"},
            {"command": "tepeavcisi", "description": "Uzun yükseliş ve hacim zayıflaması adayları"},
            {"command": "akumulasyon", "description": "Akümülasyon ve hacim artışı adayları"},
        ]
        scopes = [
            {"type": "default"},
            {"type": "all_private_chats"},
            {"type": "all_group_chats"},
            {"type": "all_chat_administrators"},
            {"type": "chat", "chat_id": int(config.CHAT_ID)},
            {"type": "chat_administrators", "chat_id": int(config.CHAT_ID)},
        ]
        for scope in scopes:
            self._request("deleteMyCommands", json={"scope": scope}, timeout=15)
        for scope in scopes:
            self._request("setMyCommands", json={"commands": commands, "scope": scope}, timeout=15)
        # Read back the actual group-specific menu so deployment logs prove what Telegram stored.
        actual = self._request("getMyCommands", json={"scope": {"type": "chat", "chat_id": int(config.CHAT_ID)}}, timeout=15)
        log.info("Telegram grup komut menüsü doğrulandı: %s", [item.get("command") for item in (actual or [])])
        return actual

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
