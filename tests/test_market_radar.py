import unittest

from app.market_radar import analyze_intraday_wick, analyze_weekly_pullback, format_liquidation_zones, summarize_order_book


def candles_fixture():
    rows = []
    for i in range(50):
        close = 100 + i * 0.7
        rows.append({
            "time": i * 14400,
            "open": close - 0.3,
            "close": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "vol": 100,
        })
    rows[-1].update({
        "open": 128.0, "close": 127.0,
        "high": 136.0, "low": 125.0, "vol": 220,
    })
    rows.append({
        "time": 50 * 14400, "open": 127, "close": 129,
        "high": 130, "low": 126, "vol": 1,
    })
    return rows


class MarketRadarTests(unittest.TestCase):
    def test_weekly_gainer_upper_wick_sweep_is_detected(self):
        result = analyze_weekly_pullback(candles_fixture())
        self.assertIsNotNone(result)
        self.assertGreaterEqual(result["weekly_change"], 18)
        self.assertGreaterEqual(result["drawdown"], 2)
        self.assertTrue(result["swept_high"])
        self.assertTrue(result["rejection"])
        self.assertGreaterEqual(result["upper_wick_pct"], 30)

    def test_order_book_summary_uses_price_times_quantity(self):
        book = {
            "timestamp": 1760000000000,
            "asks": [[101, 10, 1], [102.5, 5, 1]],
            "bids": [[99, 8, 1], [98.0, 4, 1]],
        }
        result = summarize_order_book(book, 100, contract_size=0.1)
        self.assertEqual(result["ask_notional"], (1010 + 512.5) * 0.1)
        self.assertEqual(result["bid_notional"], (792 + 392) * 0.1)
        self.assertEqual(result["sell_wall_price"], 101)
        self.assertEqual(result["sell_wall_usdt"], 101.0)



    def test_15m_upper_wick_sweep_is_detected(self):
        rows = []
        for i in range(20):
            close = 10 + i * 0.1
            rows.append({
                "open": close - 0.02, "close": close,
                "high": close + 0.05, "low": close - 0.05, "vol": 100,
            })
        rows[-1].update({
            "open": 11.7, "close": 11.65,
            "high": 12.0, "low": 11.5, "vol": 180,
        })
        rows.append({"open": 11.65, "close": 11.7, "high": 11.8, "low": 11.6, "vol": 1})
        result = analyze_intraday_wick(rows)
        self.assertTrue(result["swept_high"])
        self.assertTrue(result["rejection"])
        self.assertGreaterEqual(result["upper_wick_pct"], 30)

    def test_liquidation_map_intensity_is_not_formatted_as_dollars(self):
        text = format_liquidation_zones({
            "above": [(1.25, 150.0)],
            "below": [(1.10, 90.0)],
        })
        self.assertIn("1.25 (yoğunluk 150.0)", text)
        self.assertNotIn("$", text)

    def test_shallow_weekly_move_is_not_a_watch_candidate(self):
        rows = candles_fixture()
        for i, row in enumerate(rows[:-1]):
            close = 100 + i * 0.2
            row["close"] = close
            row["open"] = close - 0.1
            row["high"] = close + 0.5
            row["low"] = close - 0.5
        self.assertIsNone(analyze_weekly_pullback(rows))


if __name__ == "__main__":
    unittest.main()
