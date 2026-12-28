import unittest

from app.retest_radar import classify_retest_candle


class RetestRadarTests(unittest.TestCase):
    def test_long_breakout_retest_is_preparation_not_signal(self):
        state = {"side": "LONG", "phase": "BREAKOUT", "level": 10.0}
        candle = {"open": 10.02, "close": 10.08, "high": 10.15, "low": 9.98}
        event, updated = classify_retest_candle(state, candle, 1.0)
        self.assertEqual(event, "RETEST_CONFIRMED")
        self.assertEqual(updated["phase"], "RETEST")
        self.assertAlmostEqual(updated["retest_extreme"], 9.98)

    def test_long_continuation_requires_volume_confirmation(self):
        state = {"side": "LONG", "phase": "RETEST", "level": 10.0,
                 "retest_extreme": 9.95, "retest_trigger": 10.2}
        candle = {"open": 10.18, "close": 10.25, "high": 10.3, "low": 10.15}
        event, _ = classify_retest_candle(state, candle, 1.1)
        self.assertIsNone(event)
        event, _ = classify_retest_candle(state, candle, 1.3)
        self.assertEqual(event, "CONFIRMED")

    def test_failed_long_retest_is_invalidated(self):
        state = {"side": "LONG", "phase": "RETEST", "level": 10.0,
                 "retest_extreme": 9.95, "retest_trigger": 10.2}
        candle = {"open": 9.95, "close": 9.88, "high": 10.0, "low": 9.8}
        event, _ = classify_retest_candle(state, candle, 2.0)
        self.assertEqual(event, "INVALIDATED")

    def test_short_retest_and_continuation(self):
        state = {"side": "SHORT", "phase": "BREAKOUT", "level": 10.0}
        candle = {"open": 9.98, "close": 9.90, "high": 10.04, "low": 9.85}
        event, updated = classify_retest_candle(state, candle, 1.0)
        self.assertEqual(event, "RETEST_CONFIRMED")
        self.assertEqual(updated["phase"], "RETEST")
        next_candle = {"open": 9.86, "close": 9.80, "high": 9.9, "low": 9.75}
        event, _ = classify_retest_candle(updated, next_candle, 1.3)
        self.assertEqual(event, "CONFIRMED")


if __name__ == "__main__":
    unittest.main()
