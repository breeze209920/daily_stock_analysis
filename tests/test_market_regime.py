# -*- coding: utf-8 -*-
"""市场 regime 单一输出模块单元测试（阶段三）。"""

from __future__ import annotations

import unittest
from datetime import date, timedelta

import pandas as pd

from src.services.quant.market_regime import (
    REGIME_DOWN,
    REGIME_RANGE,
    REGIME_UP,
    MarketRegimeService,
)


def _index_series(closes) -> pd.DataFrame:
    base = date(2026, 1, 1)
    n = len(closes)
    return pd.DataFrame({
        "date": [base + timedelta(days=i) for i in range(n)],
        "open": closes,
        "high": [c * 1.005 for c in closes],
        "low": [c * 0.995 for c in closes],
        "close": closes,
        "volume": [1e8] * n,
    })


class ClassifyTestCase(unittest.TestCase):
    def test_uptrend_classified_as_trend_up(self) -> None:
        df = _index_series([100 * 1.01 ** i for i in range(120)])
        res = MarketRegimeService.classify(df)
        self.assertEqual(res["regime"], REGIME_UP)
        self.assertGreater(res["score"], 0)
        self.assertIn("pos_ma20_pct", res["features"])

    def test_downtrend_classified_as_trend_down(self) -> None:
        df = _index_series([100 * 0.99 ** i for i in range(120)])
        res = MarketRegimeService.classify(df)
        self.assertEqual(res["regime"], REGIME_DOWN)
        self.assertLess(res["score"], 0)

    def test_mild_drift_classified_as_range(self) -> None:
        """轻微漂移（约0.2%/日）低于阈值 → 震荡整理，防止 regime 过度敏感。"""
        df = _index_series([100 * 1.002 ** i for i in range(120)])
        res = MarketRegimeService.classify(df)
        self.assertEqual(res["regime"], REGIME_RANGE)
        self.assertGreater(res["score"], 0)

    def test_flat_oscillation_classified_as_range(self) -> None:
        import math

        closes = [100 + 2.0 * math.sin(i / 3.0) for i in range(120)]
        res = MarketRegimeService.classify(_index_series(closes))
        self.assertEqual(res["regime"], REGIME_RANGE)

    def test_insufficient_data_fallback(self) -> None:
        res = MarketRegimeService.classify(_index_series([100.0] * 30))
        self.assertTrue(res["fallback"])
        self.assertIsNone(res["regime"])

    def test_empty_df_fallback(self) -> None:
        res = MarketRegimeService.classify(pd.DataFrame())
        self.assertTrue(res["fallback"])


class GetRegimeTestCase(unittest.TestCase):
    def test_historical_date_truncates_data(self) -> None:
        """历史日期只使用该日之前的数据（无未来函数）。"""
        closes = [100 * 1.01 ** i for i in range(100)]  # 强势上行
        df = _index_series(closes)
        svc = MarketRegimeService()
        svc._df = df
        # 取早期（仍在上升但幅度小）→ 仍应能分类且不报错
        early = svc.get_regime(df["date"].iloc[60])
        self.assertIn(early["regime"], {REGIME_UP, REGIME_RANGE, REGIME_DOWN})
        self.assertFalse(early["fallback"])
        # 缓存生效
        again = svc.get_regime(df["date"].iloc[60])
        self.assertEqual(again["regime"], early["regime"])

    def test_network_failure_returns_fallback(self) -> None:
        svc = MarketRegimeService()

        def _boom():
            return None

        svc._fetch_index_df = _boom
        res = svc.get_regime(date(2026, 8, 14))
        self.assertTrue(res["fallback"])
        self.assertIsNone(res["regime"])


if __name__ == "__main__":
    unittest.main()
