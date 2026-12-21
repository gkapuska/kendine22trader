import json, os, time
from app.config import STATE_FILE, COOLDOWN_HOURS

def _load():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f: return json.load(f)
    except (OSError, ValueError): return {}

def allowed_signal(key):
    state = _load()
    now = time.time()
    previous = state.get(key, 0)
    if now - previous < COOLDOWN_HOURS * 3600:
        return False
    state[key] = now
    try:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        with open(STATE_FILE, "w", encoding="utf-8") as f: json.dump(state, f)
    except OSError:
        pass
    return True
