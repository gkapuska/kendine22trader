import unittest

from app.analysis.levels import fibonacci_levels


def sample_candles(side):
    rows = []
    for i in range(12):
        if side == "LONG":
            low, high = (10.0, 11.0) if i == 0 else (15.0, 16.0)
            if i == 8:
                low, high = 18.0, 20.0
        else:
            low, high = (18.0, 20.0) if i == 0 else (15.0, 16.0)
            if i == 8:
                low, high = 10.0, 11.0
        rows.append({"low": low, "high": high})
    return rows


class FibonacciLevelTests(unittest.TestCase):
    def test_long_extensions_are_above_swing_high(self):
        result = fibonacci_levels(sample_candles("LONG"), 19.0, "LONG")
        self.assertIsNotNone(result)
        self.assertEqual(result["swing_low"], 10.0)
        self.assertEqual(result["swing_high"], 20.0)
        self.assertGreater(result["extensions"][0]["price"], 20.0)

    def test_short_extensions_are_below_swing_low(self):
        result = fibonacci_levels(sample_candles("SHORT"), 11.0, "SHORT")
        self.assertIsNotNone(result)
        self.assertEqual(result["swing_low"], 10.0)
        self.assertEqual(result["swing_high"], 20.0)
        self.assertLess(result["extensions"][0]["price"], 10.0)

    def test_rejects_insufficient_history(self):
        self.assertIsNone(fibonacci_levels(sample_candles("LONG")[:5], 19.0, "LONG"))


if __name__ == "__main__":
    unittest.main()
