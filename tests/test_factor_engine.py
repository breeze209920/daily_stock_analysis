# -*- coding: utf-8 -*-
"""
单元测试：多维因子库 (Trend, Volatility, VolumePrice Factors)
"""

import unittest
import numpy as np
import pandas as pd
from src.core.factors.trend_factors import TrendFactorProvider
from src.core.factors.volatility_factors import VolatilityFactorProvider
from src.core.factors.volume_price_factors import VolumePriceFactorProvider


def _create_sample_df(n: int = 50) -> pd.DataFrame:
    dates = pd.date_range("2026-01-01", periods=n, freq="B")
    np.random.seed(42)
    close = 100.0 + np.cumsum(np.random.randn(n) * 1.5)
    high = close + np.random.rand(n) * 2.0
    low = close - np.random.rand(n) * 2.0
    open_p = (high + low) / 2.0
    volume = np.random.randint(10000, 50000, size=n)

    return pd.DataFrame(
        {
            "date": dates,
            "open": open_p,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        }
    )


class TestFactorEngine(unittest.TestCase):
    def setUp(self):
        self.df = _create_sample_df(60)

    def test_trend_factors_computation(self):
        provider = TrendFactorProvider()
        res = provider.compute(self.df)

        self.assertTrue(res["available"])
        self.assertIn("ma5", res)
        self.assertIn("ma10", res)
        self.assertIn("ma20", res)
        self.assertIn("ma_alignment", res)
        self.assertIn("supertrend_direction", res)
        self.assertIn("supertrend_line", res)
        self.assertIn(res["ma_alignment"], ["bullish", "bearish", "consolidating"])

    def test_volatility_factors_computation(self):
        provider = VolatilityFactorProvider()
        res = provider.compute(self.df)

        self.assertTrue(res["available"])
        self.assertIn("atr14", res)
        self.assertIn("boll_upper", res)
        self.assertIn("boll_lower", res)
        self.assertIn("boll_bandwidth", res)
        self.assertIn("is_bollinger_squeeze", res)
        self.assertIsInstance(res["is_bollinger_squeeze"], bool)

    def test_volume_price_factors_computation(self):
        provider = VolumePriceFactorProvider()
        res = provider.compute(self.df)

        self.assertTrue(res["available"])
        self.assertIn("obv", res)
        self.assertIn("is_obv_bullish", res)
        self.assertIn("vwap", res)
        self.assertIn("vwap_bias_pct", res)
        self.assertIn("mfi", res)
        self.assertTrue(0 <= res["mfi"] <= 100)


if __name__ == "__main__":
    unittest.main()
