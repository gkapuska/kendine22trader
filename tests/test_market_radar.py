from app.market_radar import analyze_weekly_pullback, summarize_order_book


def _candles():
    rows = []
    for i in range(42):
        close = 100 + i * 0.7
        rows.append({
            "time": i * 14400,
            "open": close - 0.3,
            "close": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "vol": 100,
        })
    # A closed upper-wick sweep beyond the prior 12-candle high.
    rows[-1].update({
        "open": 128.0,
        "close": 127.0,
        "high": 136.0,
        "low": 125.0,
        "vol": 220,
    })
    # Add a still-forming candle; analysis must ignore it.
    rows.append({
        "time": 42 * 14400, "open": 127, "close": 129,
        "high": 130, "low": 126, "vol": 1,
    })
    return rows


def test_weekly_gainer_upper_wick_sweep_is_detected():
    result = analyze_weekly_pullback(_candles())
    assert result is not None
    assert result["weekly_change"] >= 18
    assert result["drawdown"] >= 2
    assert result["swept_high"] is True
    assert result["rejection"] is True
    assert result["upper_wick_pct"] >= 30


def test_order_book_summary_uses_price_times_quantity():
    book = {
        "timestamp": 1760000000000,
        "asks": [[101, 10, 1], [102.5, 5, 1]],
        "bids": [[99, 8, 1], [97.5, 4, 1]],
    }
    result = summarize_order_book(book, 100)
    assert result["ask_notional"] == 1010 + 512.5
    assert result["bid_notional"] == 792 + 390
    assert result["sell_wall_price"] == 101
    assert result["sell_wall_usdt"] == 1010


def test_weekly_radar_ignores_unconfirmed_or_shallow_weekly_move():
    rows = _candles()
    for row in rows[:-1]:
        row["close"] = 100 + (row["time"] / 14400) * 0.2
        row["open"] = row["close"] - 0.1
        row["high"] = row["close"] + 0.5
        row["low"] = row["close"] - 0.5
    assert analyze_weekly_pullback(rows) is None
