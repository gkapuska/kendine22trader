import json, os, time
from app.config import STATE_FILE

COOLDOWN_HOURS = 12


def _load():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def allowed_signal(key, price=None, atr=None):
    """Suppress repeats until cooldown expires or price has materially reset."""
    state = _load()
    now = time.time()
    previous = state.get(key, {})
    if isinstance(previous, (int, float)):  # migrate older timestamp-only state
        previous = {"time": previous, "price": None}
    previous_time = float(previous.get("time", 0) or 0)
    previous_price = previous.get("price")

    if now - previous_time < COOLDOWN_HOURS * 3600:
        if price is None or previous_price is None:
            return False
        try:
            movement = abs(float(price) - float(previous_price))
            reset_distance = max(abs(float(price)) * 0.012, float(atr or 0) * 1.0)
            if movement < reset_distance:
                return False
        except (TypeError, ValueError):
            return False

    state[key] = {"time": now, "price": float(price) if price is not None else None}
    try:
        folder = os.path.dirname(STATE_FILE)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f)
    except OSError:
        pass
    return True


def daily_signal_allowed():
    state = _load()
    day = time.strftime('%Y-%m-%d', time.gmtime(time.time() + 3 * 3600))
    return state.get('_daily_signal_day') != day


def mark_daily_signal():
    state = _load()
    state['_daily_signal_day'] = time.strftime('%Y-%m-%d', time.gmtime())
    try:
        folder = os.path.dirname(STATE_FILE)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(STATE_FILE, 'w', encoding='utf-8') as f:
            json.dump(state, f)
    except OSError:
        pass
