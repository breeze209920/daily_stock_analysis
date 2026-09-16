# -*- coding: utf-8 -*-
"""
单元测试：多维因子库 (Trend, Volatility, VolumePrice Factors)
"""

import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import numpy as np
import pandas as pd

from src.core.factors.trend_factors import TrendFactorProvider
from src.core.factors.volatility_factors import VolatilityFactorProvider
from src.core.factors.volume_price_factors import VolumePriceFactorProvider
from src.nodes.backtest_engine.factor_selection import factor_engine as factor_engine_module
from src.nodes.backtest_engine.factor_selection.factor_engine import FactorEngine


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


class _FilteringFinaStub:
    """按传入查询条件真实过滤的假 mongodb（只实现 fina_indicator 用到的条件）。

    若直接用 ``AsyncMock(return_value=全量文档)``，会绕过查询条件本身，
    于是测不到「按调仓日截断」这一真实行为（mock 掉了风险层）。
    """

    def __init__(self, docs):
        self._docs = docs

    @staticmethod
    def _match_branch(doc, branch) -> bool:
        for field, cond in branch.items():
            value = doc.get(field)
            if isinstance(cond, dict):
                if "$ne" in cond and value == cond["$ne"]:
                    return False
                if "$lte" in cond and (value is None or value > cond["$lte"]):
                    return False
            elif value != cond:
                return False
        return True

    @classmethod
    def _match(cls, doc, query) -> bool:
        codes = set((query.get("ts_code") or {}).get("$in") or [])
        if codes and doc["ts_code"] not in codes:
            return False
        branches = query.get("$or")
        if not branches:
            return True
        return any(cls._match_branch(doc, branch) for branch in branches)

    async def find_many(self, collection, query, projection=None, sort=None,
                        limit=0, skip=0):
        return [doc for doc in self._docs if self._match(doc, query)]


class TestFinaPointInTime(unittest.TestCase):
    """财务数据必须按调仓日做 point-in-time 截断，否则回测存在前视偏差。"""

    def setUp(self):
        self.engine = FactorEngine()
        self.docs = [
            {"ts_code": "600000.SH", "end_date": "20250630", "roe": 0.03},
            {"ts_code": "600000.SH", "end_date": "20260331", "roe": 0.09},  # 调仓日之后的财报
        ]

    def test_query_is_bounded_by_as_of_date(self):
        mock_find = AsyncMock(return_value=self.docs)
        with patch.object(factor_engine_module.mongo_manager, "find_many", mock_find):
            asyncio.run(self.engine._load_fina_data(["600000.SH"], as_of_date="20250930"))

        branches = mock_find.await_args.args[1]["$or"]
        # 分支一：已披露且披露日不晚于调仓日
        self.assertIn({"pub_date": {"$lte": "20250930", "$ne": None}}, branches)
        # 分支二：无披露日的老数据按报告期回落
        self.assertIn({"pub_date": None, "end_date": {"$lte": "20250930"}}, branches)

    def test_future_report_is_excluded(self):
        fake = _FilteringFinaStub(self.docs)
        with patch.object(factor_engine_module.mongo_manager, "find_many", fake.find_many):
            past = asyncio.run(
                self.engine._load_fina_data(["600000.SH"], as_of_date="20250930")
            )
        # 只能用 2025Q2 的财报，不能用到 2026Q1
        self.assertEqual(past["600000.SH"].iloc[0]["roe"], 0.03)

        with patch.object(factor_engine_module.mongo_manager, "find_many", fake.find_many):
            later = asyncio.run(
                self.engine._load_fina_data(["600000.SH"], as_of_date="20260630")
            )
        # 调仓日在两份财报之后时，取最近一次披露的那份
        self.assertEqual(later["600000.SH"].iloc[0]["roe"], 0.09)

    def test_disclosure_lag_is_modeled(self):
        """披露滞后：报告期已过但尚未披露的财报不可用。"""
        docs = [
            {"ts_code": "600000.SH", "end_date": "20241231",
             "pub_date": "20250401", "roe": 0.02},
            {"ts_code": "600000.SH", "end_date": "20250331",
             "pub_date": "20250430", "roe": 0.03},
        ]
        fake = _FilteringFinaStub(docs)
        with patch.object(factor_engine_module.mongo_manager, "find_many", fake.find_many):
            # 4/15：一季报（4/30 披露）尚不可见，只能用年报（4/1 披露）
            before = asyncio.run(
                self.engine._load_fina_data(["600000.SH"], as_of_date="20250415")
            )
            # 5/6：一季报已披露，应切换到一季报
            after = asyncio.run(
                self.engine._load_fina_data(["600000.SH"], as_of_date="20250506")
            )

        self.assertEqual(before["600000.SH"].iloc[0]["roe"], 0.02)
        self.assertEqual(after["600000.SH"].iloc[0]["roe"], 0.03)

    def test_missing_pub_date_falls_back_to_end_date(self):
        """老数据缺少 pub_date 时按报告期回落，保持兼容。"""
        docs = [{"ts_code": "600000.SH", "end_date": "20240630", "roe": 0.05}]
        fake = _FilteringFinaStub(docs)
        with patch.object(factor_engine_module.mongo_manager, "find_many", fake.find_many):
            usable = asyncio.run(
                self.engine._load_fina_data(["600000.SH"], as_of_date="20250930")
            )
            # 调仓日早于报告期时应为空（回退分支同样只放行不晚于调仓日的记录）
            unusable = asyncio.run(
                self.engine._load_fina_data(["600000.SH"], as_of_date="20240101")
            )

        self.assertEqual(usable["600000.SH"].iloc[0]["roe"], 0.05)
        self.assertEqual(unusable, {})


if __name__ == "__main__":
    unittest.main()
