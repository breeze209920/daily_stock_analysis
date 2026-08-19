# -*- coding: utf-8 -*-
"""ML OOS 报告脚本纯函数单元测试（阶段二门槛 #3）。"""

from __future__ import annotations

import unittest
from datetime import date, timedelta

import pandas as pd

from scripts.ml_oos_report import _future_label, _metrics


def _df(closes, highs=None) -> pd.DataFrame:
    highs = highs or [max(c, c * 1.01) for c in closes]
    base = date(2026, 7, 1)
    return pd.DataFrame({
        "date": [base + timedelta(days=i) for i in range(len(closes))],
        "open": closes,
        "high": highs,
        "low": [c * 0.99 for c in closes],
        "close": closes,
        "volume": [1.0] * len(closes),
    })


class FutureLabelTestCase(unittest.TestCase):
    def test_label_uses_next_horizon_high(self) -> None:
        # idx=0：未来3日最高 = max(high[1..3])；close[0]=10，high[1]=10.5 → +5% > 2% → 1
        df = _df(closes=[10.0, 10.2, 10.4, 10.3, 10.1],
                 highs=[10.1, 10.5, 10.6, 10.5, 10.2])
        self.assertEqual(_future_label(df, 0, horizon=3), 1)
        # idx=1：未来3日最高 = max(high[2..4]) = 10.6 vs close[1]=10.2 → +3.9% > 2% → 1
        self.assertEqual(_future_label(df, 1, horizon=3), 1)

    def test_label_below_threshold(self) -> None:
        df = _df(closes=[10.0, 10.05, 10.04, 10.06, 10.02],
                 highs=[10.05, 10.08, 10.07, 10.09, 10.05])
        # max(high[1..3]) = 10.09 vs close 10.0 → +0.9% ≤ 2% → 0
        self.assertEqual(_future_label(df, 0, horizon=3), 0)

    def test_insufficient_future_bars_returns_none(self) -> None:
        df = _df(closes=[10.0, 10.1, 10.2])
        self.assertIsNone(_future_label(df, 0, horizon=3))


class MetricsTestCase(unittest.TestCase):
    def test_perfect_and_random(self) -> None:
        perfect = [{"prob": 0.9, "label": 1}, {"prob": 0.1, "label": 0}]
        m = _metrics(perfect)
        self.assertEqual(m["n"], 2)
        self.assertEqual(m["hit_rate"], 1.0)
        self.assertAlmostEqual(m["brier"], 0.01)
        self.assertAlmostEqual(m["auc"], 1.0)

        coin = [{"prob": 0.5, "label": 1}, {"prob": 0.5, "label": 0}]
        m2 = _metrics(coin)
        self.assertEqual(m2["hit_rate"], 0.5)
        self.assertAlmostEqual(m2["brier"], 0.25)

    def test_empty(self) -> None:
        self.assertEqual(_metrics([])["n"], 0)


if __name__ == "__main__":
    unittest.main()
