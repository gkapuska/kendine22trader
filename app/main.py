import logging, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from app import config
from app.telegram_bot import TelegramBot, TelegramPollingConflict
from app.scanner import Scanner
from app.commands import Commands

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path not in ("/health", "/"):
            self.send_response(404); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"ok")
    def do_HEAD(self):
        self.send_response(200); self.end_headers()
    def log_message(self, *args):
        pass

def health_server():
    HTTPServer(("0.0.0.0", int(__import__("os").getenv("PORT", "10000"))), HealthHandler).serve_forever()

def main():
    bot = TelegramBot()
    try:
        bot.set_commands()
        logging.info("Telegram komut menüsü güncellendi.")
    except Exception:
        logging.exception("Telegram komut menüsü güncellenemedi")
    scanner = Scanner(bot)
    commands = Commands(bot, scanner)
    threading.Thread(target=health_server, daemon=True).start()

    def scan_loop():
        while True:
            try:
                logging.info("Tarama başladı.")
                scanner.scan_once()
                logging.info("Tarama tamamlandı.")
            except Exception:
                logging.exception("Tarama döngüsü hatası")
            time.sleep(config.SCAN_INTERVAL_MINUTES * 60)

    threading.Thread(target=scan_loop, daemon=True).start()
    logging.info("Telegram bot başlatıldı.")
    while True:
        try:
            bot.poll(commands.handle)
        except TelegramPollingConflict:
            # During a rolling deploy, the old poller must not reconnect after 409.
            logging.warning("Telegram polling başka bir örneğe geçti; bu eski örnek kapanıyor.")
            return
        except Exception:
            logging.exception("Telegram polling hatası")
            time.sleep(5)
