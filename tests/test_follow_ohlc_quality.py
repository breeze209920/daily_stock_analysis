import unittest

from src.sim_trading.ohlc_quality import analyze_ohlc


class FollowOhlcQualityTests(unittest.TestCase):
    def test_strong_close_is_executable(self):
        result = analyze_ohlc(
            {
                "open": 9.8,
                "high": 10.4,
                "low": 9.75,
                "close": 10.25,
                "prev_close": 9.7,
                "pred_low": 9.9,
                "pred_high": 10.8,
                "pred_base_close": 10.65,
                "amplitude_pct": 6.6,
                "turnover_rate": 6.0,
                "amount_yi": 15.0,
            }
        )
        self.assertTrue(result["available"])
        self.assertTrue(result["execution_eligible"])
        self.assertGreaterEqual(result["quality_score"], 65)
        self.assertIn(result["quality_grade"], {"A", "B"})
        self.assertEqual(result["ohlc"]["close"], 10.25)

    def test_long_upper_wick_is_watch_only(self):
        result = analyze_ohlc(
            {
                "open": 9.8,
                "high": 10.8,
                "low": 9.75,
                "close": 9.9,
                "prev_close": 9.8,
                "pred_low": 9.6,
                "pred_high": 10.9,
                "pred_base_close": 10.2,
                "amplitude_pct": 10.8,
                "turnover_rate": 7.0,
                "amount_yi": 8.0,
            }
        )
        self.assertFalse(result["execution_eligible"])
        self.assertIn("未通过", result["execution_reason"])
        self.assertTrue(
            any(
                gate["id"] == "upper_wick" and not gate["passed"]
                for gate in result["quality_gates"]
            )
        )

    def test_missing_ohlc_fails_closed(self):
        result = analyze_ohlc(
            {
                "close": 10.0,
                "pred_low": 9.6,
                "pred_high": 10.6,
                "amplitude_pct": 4.0,
            }
        )
        self.assertFalse(result["available"])
        self.assertFalse(result["execution_eligible"])
        self.assertIn("禁止生成新开仓计划", result["execution_reason"])

    def test_entry_band_uses_near_zone_not_exact_predicted_low(self):
        result = analyze_ohlc(
            {
                "open": 9.8,
                "high": 10.4,
                "low": 9.75,
                "close": 10.25,
                "prev_close": 9.7,
                "pred_low": 9.9,
                "pred_high": 10.8,
                "amplitude_pct": 6.6,
                "turnover_rate": 6.0,
                "amount_yi": 15.0,
            },
            buy_tolerance_pct=0.5,
            sell_tolerance_pct=2.0,
        )
        self.assertGreater(result["entry_band_high"], 9.9)
        self.assertLess(result["entry_band_low"], 9.9)
        self.assertAlmostEqual(result["entry_band_high"], 9.95)

    def test_quality_space_uses_predicted_close_not_wick_high(self):
        result = analyze_ohlc(
            {
                "open": 23.00,
                "high": 23.60,
                "low": 21.90,
                "close": 22.07,
                "prev_close": 22.37,
                "pred_low": 22.33,
                "pred_high": 23.65,
                "pred_base_close": 22.07,
                "amplitude_pct": 7.6,
                "turnover_rate": 8.6,
                "amount_yi": 15.0,
            }
        )

        self.assertTrue(result["available"])
        self.assertAlmostEqual(
            result["features"]["predicted_upside_pct"], 7.16, places=2
        )
        self.assertAlmostEqual(
            result["features"]["predicted_close_upside_pct"], 0.0, places=2
        )
        space_gate = next(
            gate
            for gate in result["quality_gates"]
            if gate["id"] == "predicted_space"
        )
        self.assertEqual(space_gate["label"], "收盘空间")
        self.assertFalse(space_gate["passed"])
        self.assertFalse(result["execution_eligible"])
        self.assertEqual(result["quality_grade"], "D")

    def test_weak_shape_is_a_quality_hint_not_a_hard_gate(self):
        result = analyze_ohlc(
            {
                "open": 10.1,
                "high": 10.25,
                "low": 9.9,
                "close": 10.0,
                "prev_close": 10.2,
                "pred_low": 9.8,
                "pred_high": 10.8,
                "pred_base_close": 10.35,
                "amplitude_pct": 4.0,
                "turnover_rate": 6.0,
                "amount_yi": 15.0,
            }
        )

        bullish_gate = next(
            gate for gate in result["quality_gates"] if gate["id"] == "bullish_body"
        )
        self.assertFalse(bullish_gate["passed"])
        self.assertTrue(result["execution_eligible"])

    def test_missing_predicted_close_never_falls_back_to_wick_high(self):
        result = analyze_ohlc(
            {
                "open": 10.0,
                "high": 10.4,
                "low": 9.9,
                "close": 10.2,
                "prev_close": 10.0,
                "pred_low": 9.9,
                "pred_high": 11.8,
                "amplitude_pct": 5.0,
                "turnover_rate": 6.0,
                "amount_yi": 15.0,
            }
        )

        self.assertIsNone(result["features"]["predicted_close_upside_pct"])
        space_gate = next(
            gate for gate in result["quality_gates"] if gate["id"] == "predicted_space"
        )
        self.assertFalse(space_gate["passed"])
        self.assertFalse(result["execution_eligible"])


if __name__ == "__main__":
    unittest.main()
