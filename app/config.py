import os
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

def _int(name, default):
    try: return int(os.getenv(name, default))
    except (TypeError, ValueError): return int(default)

def _float(name, default):
    try: return float(os.getenv(name, default))
    except (TypeError, ValueError): return float(default)

def _bool(name, default="false"):
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")

BOT_VERSION = "GENCAY-2026.12.28-retest"
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "-1004499951553").strip()
LONG_TOPIC_ID = _int("TELEGRAM_LONG_TOPIC_ID", 67700)
SHORT_TOPIC_ID = _int("TELEGRAM_SHORT_TOPIC_ID", 54274)
COMMAND_TOPIC_ID = _int("TELEGRAM_COMMAND_TOPIC_ID", 1)
ALLOWED_USER_IDS = {x.strip() for x in os.getenv("ALLOWED_USER_IDS", "").split(",") if x.strip()}
OPEN_TO_GROUP_MEMBERS = _bool("OPEN_TO_GROUP_MEMBERS", "true")
SCAN_INTERVAL_MINUTES = max(5, _int("SCAN_INTERVAL_MINUTES", os.getenv("SCAN_INTERVAL_MIN", 15)))
MAX_COINS = max(10, _int("MAX_COINS", 100))
MIN_TURNOVER_USDT = _float("MIN_TURNOVER_USDT", os.getenv("MIN_VOL_USDT", 50_000))
AUTO_SIGNALS_ENABLED = _bool("AUTO_SIGNALS_ENABLED", "true")
COOLDOWN_HOURS = max(1, _int("COOLDOWN_HOURS", 4))
REQUEST_TIMEOUT_SECONDS = max(5, _int("REQUEST_TIMEOUT_SECONDS", 12))
STATE_FILE = os.getenv("STATE_FILE", "/tmp/kendine22trader_state.json")
