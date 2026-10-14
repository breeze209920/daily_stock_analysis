# -*- coding: utf-8 -*-
"""跟随价值信号（三重确认）判定规则。"""

import unittest

from src.services.follow_value_signal import (
    FollowSignalThresholds,
    evaluate_follow_value_signal,
)

TH = FollowSignalThresholds(volume_ratio=1.2, min_hit_rate=0.5)


class FollowValueSignalTests(unittest.TestCase):
    def _sig(self, **kw):
        kw.setdefault("enabled", True)
        kw.setdefault("thresholds", TH)
        return evaluate_follow_value_signal(**kw)

    def test_buy_zone_needs_price_volume_and_ledger(self):
        sig = self._sig(price=8.62, predicted_low=8.70, predicted_high=8.92, volume_ratio=1.6, ledger_hit_rate=0.67)
        self.assertEqual(sig["action"], "buy_zone")
        self.assertEqual(sig["label"], "买点临近")
        self.assertIn("量比≥1.2", " ".join(sig["confirmed_by"]))

    def test_price_alone_is_not_enough(self):
        sig = self._sig(price=8.62, predicted_low=8.70, predicted_high=8.92, volume_ratio=0.8, ledger_hit_rate=0.67)
        self.assertEqual(sig["action"], "none")
        self.assertIn("量比不足", sig["reason"])

    def test_low_ledger_hit_rate_blocks_everything(self):
        sig = self._sig(price=8.62, predicted_low=8.70, predicted_high=8.92, volume_ratio=2.0, ledger_hit_rate=0.33)
        self.assertEqual(sig["action"], "none")
        self.assertIn("台账命中率", sig["reason"])

    def test_sell_zone(self):
        sig = self._sig(price=8.90, predicted_low=8.70, predicted_high=8.92, volume_ratio=1.5, ledger_hit_rate=0.7)
        self.assertEqual(sig["action"], "sell_zone")
        self.assertEqual(sig["label"], "卖出区间")

    def test_breakdown_does_not_need_volume(self):
        sig = self._sig(price=8.50, predicted_low=8.70, predicted_high=8.92, volume_ratio=0.5, ledger_hit_rate=0.7)
        self.assertEqual(sig["action"], "breakdown")
        self.assertIn("跌破", sig["reason"])

    def test_middle_of_range_has_no_signal(self):
        sig = self._sig(price=8.80, predicted_low=8.70, predicted_high=8.92, volume_ratio=3.0, ledger_hit_rate=0.9)
        self.assertEqual(sig["action"], "none")
        self.assertIn("中部", sig["reason"])

    def test_missing_inputs_are_safe(self):
        self.assertEqual(self._sig(price=None, predicted_low=8.7, predicted_high=8.9)["action"], "none")
        self.assertEqual(self._sig(price=8.8, predicted_low=0, predicted_high=8.9)["action"], "none")
        self.assertEqual(
            evaluate_follow_value_signal(price=8.6, predicted_low=8.7, predicted_high=8.9, enabled=False)["action"],
            "none",
        )


if __name__ == "__main__":
    unittest.main()
