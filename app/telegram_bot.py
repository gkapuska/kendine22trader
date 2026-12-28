import logging
import requests
from app import config

log = logging.getLogger(__name__)


class TelegramBot:
    def __init__(self):
        if not config.BOT_TOKEN:
            raise RuntimeError("TELEGRAM_BOT_TOKEN tanımlı değil.")
        self.base = f"https://api.telegram.org/bot{config.BOT_TOKEN}"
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
            raise RuntimeError(
                f"Telegram API hatası (HTTP {response.status_code}): {description}"
            )
        return payload.get("result")

    def set_commands(self):
        # Bot profile metadata is cosmetic. Telegram may rate-limit these calls;
        # never let a profile update prevent the scanner/webhook from starting.
        for method, payload in (
            ("setMyName", {"name": "GENCAY"}),
            ("setMyDescription", {"description": "GENCAY — MEXC Futures LONG/SHORT sinyal ve pozisyon takip botu."}),
            ("setMyShortDescription", {"short_description": "GENCAY MEXC Futures sinyal botu"}),
        ):
            try:
                self._request(method, json=payload)
            except Exception as exc:
                log.warning("Telegram profil bilgisi güncellenemedi (%s); çalışma devam ediyor: %s", method, exc)
        commands = [
            {"command": "durum", "description": "GENCAY sürüm, çalışma süresi ve tarama durumu"},
            {"command": "hacim", "description": "MEXC 24 saatlik en yüksek hacimli coinler"},
            {"command": "24syukselen", "description": "MEXC 24 saatte en çok yükselen coinler"},
            {"command": "24sdusen", "description": "MEXC 24 saatte en çok düşen coinler"},
            {"command": "performans", "description": "Sinyal başarı oranı ve net sanal performans"},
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
        try:
            for scope in scopes:
                self._request("deleteMyCommands", json={"scope": scope}, timeout=15)
            for scope in scopes:
                self._request("setMyCommands", json={"commands": commands, "scope": scope}, timeout=15)
            actual = self._request(
                "getMyCommands",
                json={"scope": {"type": "chat", "chat_id": int(config.CHAT_ID)}},
                timeout=15,
            )
            log.info("Telegram grup komut menüsü doğrulandı: %s",
                     [item.get("command") for item in (actual or [])])
            return actual
        except Exception:
            # Menu synchronization is non-critical; keep the HTTP service and scan loop alive.
            log.exception("Telegram komut menüsü güncellenemedi; bot taraması çalışmaya devam edecek.")
            return []

    def set_webhook(self, url, secret):
        result = self._request("setWebhook", json={
            "url": url,
            "secret_token": secret,
            "allowed_updates": ["message"],
            "drop_pending_updates": False,
        }, timeout=20)
        log.info("Telegram webhook etkinleştirildi: %s", url)
        return result

    def send(self, text, topic_id=None):
        data = {
            "chat_id": config.CHAT_ID,
            "text": str(text)[:4096],
            "disable_web_page_preview": True,
        }
        if topic_id is not None:
            data["message_thread_id"] = topic_id
        return self._request("sendMessage", json=data, timeout=15)
