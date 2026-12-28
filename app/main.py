import hashlib
import hmac
import json
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app import config
from app.telegram_bot import TelegramBot
from app.scanner import Scanner
from app.commands import Commands
from app.market_radar import run_market_radar
from app.retest_radar import run_retest_radar

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def main():
    bot = TelegramBot()
    bot.set_commands()
    scanner = Scanner(bot)
    commands = Commands(bot, scanner)

    # Telegram webhooks replace long polling: during a Render rolling deploy,
    # Telegram has exactly one active webhook and no competing getUpdates loops.
    webhook_secret = hashlib.sha256(config.BOT_TOKEN.encode("utf-8")).hexdigest()

    class Handler(BaseHTTPRequestHandler):
        def _reply(self, status, body=b"ok"):
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in ("/health", "/"):
                self._reply(200)
            else:
                self._reply(404, b"not found")

        def do_HEAD(self):
            self._reply(200 if self.path in ("/health", "/") else 404, b"")

        def do_POST(self):
            if self.path != "/telegram":
                self._reply(404, b"not found")
                return
            supplied = self.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
            if not hmac.compare_digest(supplied, webhook_secret):
                self._reply(403, b"forbidden")
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 1_000_000:
                    self._reply(400, b"invalid body")
                    return
                update = json.loads(self.rfile.read(length))
                message = update.get("message") if isinstance(update, dict) else None
                if message:
                    try:
                        commands.handle(message)
                    except Exception:
                        # A malformed command must not make Telegram retry it forever.
                        logging.exception("Telegram update işlenemedi")
                self._reply(200)
            except Exception:
                logging.exception("Telegram webhook isteği çözümlenemedi")
                self._reply(400, b"bad request")

        def log_message(self, *args):
            pass

    port = int(os.getenv("PORT", "10000"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    server.daemon_threads = True

    def scan_loop():
        while True:
            try:
                logging.info("Tarama başladı.")
                scanner.scan_once()
                try:
                    market_stats = run_market_radar(scanner)
                    retest_stats = run_retest_radar(scanner)
                    scanner.last_radar_stats = {**market_stats, **{f'retest_{k}': v for k, v in retest_stats.items()}}
                except Exception:
                    logging.exception("Haftalık/tepe likidite radarı hatası")
                logging.info("Tarama tamamlandı.")
            except Exception:
                logging.exception("Tarama döngüsü hatası")
            time.sleep(config.SCAN_INTERVAL_MINUTES * 60)

    threading.Thread(target=scan_loop, daemon=True, name="market-scanner").start()

    public_url = os.getenv("RENDER_EXTERNAL_URL", "https://kendine22trader.onrender.com").rstrip("/")
    bot.set_webhook(public_url + "/telegram", webhook_secret)
    logging.info("Tek Telegram webhook dinleyicisi hazır; polling kapalı.")
    server.serve_forever()
