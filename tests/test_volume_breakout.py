import unittest

from app.analysis.volume_breakout import evaluate_volume_breakout


def candles_with_breakout(side="LONG"):
    rows = []
    price = 100.0
    for i in range(100):
        # Quiet, flat channel for the prior 48 candles.
        if i < 99:
            rows.append({
                "time": i, "open": price, "high": 101.0, "low": 99.0,
                "close": 100.0, "vol": 100.0,
            })
        else:
            close = 103.0 if side == "LONG" else 97.0
            rows.append({
                "time": i, "open": 100.0,
                "high": max(100.5, close), "low": min(99.5, close),
                "close": close, "vol": 400.0,
            })
    return rows


class VolumeBreakoutTests(unittest.TestCase):
    def test_detects_long_breakout_and_risk_levels(self):
        result = evaluate_volume_breakout(candles_with_breakout("LONG"))
        self.assertEqual(result["side"], "LONG")
        self.assertGreater(result["tp1"], result["entry"])
        self.assertGreater(result["tp2"], result["tp1"])
        self.assertLess(result["stop"], result["entry"])

    def test_detects_short_breakout(self):
        result = evaluate_volume_breakout(candles_with_breakout("SHORT"))
        self.assertEqual(result["side"], "SHORT")
        self.assertLess(result["tp1"], result["entry"])
        self.assertGreater(result["stop"], result["entry"])

    def test_rejects_insufficient_data(self):
        self.assertIsNone(evaluate_volume_breakout(candles_with_breakout()[:79]))

    def test_no_breakout_without_volume_expansion(self):
        rows = candles_with_breakout()
        rows[-1]["vol"] = 100.0
        result = evaluate_volume_breakout(rows)
        self.assertIsNone(result["side"])


if __name__ == "__main__":
    unittest.main()
