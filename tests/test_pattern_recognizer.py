# -*- coding: utf-8 -*-
"""
单元测试：经典形态识别库 (Pattern Recognizer)
"""

import unittest

import numpy as np
import pandas as pd

from src.core.factors.pattern_recognizer import PatternRecognizer


class TestPatternRecognizer(unittest.TestCase):
    def setUp(self):
        self.recognizer = PatternRecognizer()

    def test_bullish_engulfing(self):
        """测试看涨吞没形态识别"""
        n = 20
        close = np.full(n, 50.0)
        open_p = np.full(n, 50.0)
        high = np.full(n, 51.0)
        low = np.full(n, 49.0)

        # 倒数第2根：阴线 (50 -> 48)
        open_p[-2] = 50.0
        close[-2] = 48.0
        high[-2] = 50.5
        low[-2] = 47.8

        # 倒数第1根：大阳线吞没 (47.5 -> 51.0)
        open_p[-1] = 47.5
        close[-1] = 51.0
        high[-1] = 51.5
        low[-1] = 47.2

        df = pd.DataFrame({"open": open_p, "high": high, "low": low, "close": close, "volume": 10000})
        res = self.recognizer.compute(df)

        self.assertTrue(res["available"])
        self.assertIn("看涨吞没 (Bullish Engulfing)", res["patterns"])
        self.assertEqual(res["pattern_bias"], "bullish")

    def test_three_white_soldiers(self):
        """测试红三兵连续上涨形态识别"""
        n = 20
        close = np.full(n, 50.0)
        open_p = np.full(n, 49.5)
        high = np.full(n, 50.5)
        low = np.full(n, 49.0)

        # 连续三根递增阳线
        open_p[-3], close[-3] = 48.0, 50.0
        open_p[-2], close[-2] = 49.0, 52.0
        open_p[-1], close[-1] = 51.0, 54.0

        high[-3], low[-3] = 50.5, 47.8
        high[-2], low[-2] = 52.5, 48.8
        high[-1], low[-1] = 54.5, 50.8

        df = pd.DataFrame({"open": open_p, "high": high, "low": low, "close": close, "volume": 10000})
        res = self.recognizer.compute(df)

        self.assertTrue(res["available"])
        self.assertIn("红三兵 (Three White Soldiers)", res["patterns"])
        self.assertEqual(res["pattern_bias"], "bullish")

    def test_double_bottom_w(self):
        """测试双底（W底）颈线突破形态识别"""
        n = 35
        # 构造 W 形态：基础价 42，底1 40.0，颈线 46.0，底2 40.1，突破 46.5
        close = np.full(n, 42.0)
        low = close.copy()
        high = close.copy()
        open_p = close.copy()

        # 底1: index 5 (-30)
        low[-30] = 40.0
        close[-30] = 40.2
        # 颈线: index 15 (-20)
        high[-20] = 46.0
        close[-20] = 45.8
        # 底2: index 25 (-10)
        low[-10] = 40.1
        close[-10] = 40.3
        # 突破: 最后一根
        close[-1] = 46.5
        high[-1] = 47.0

        df = pd.DataFrame({"open": open_p, "high": high, "low": low, "close": close, "volume": 10000})
        res = self.recognizer.compute(df)

        self.assertTrue(res["available"])
        self.assertTrue(any("双底突破" in p for p in res["patterns"]))


if __name__ == "__main__":
    unittest.main()
