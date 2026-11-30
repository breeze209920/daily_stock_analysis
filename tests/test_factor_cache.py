# -*- coding: utf-8 -*-
"""审计 M12：FactorFeatureCache 收敛到标准 TTLCache 后的行为测试。"""

import unittest
from unittest.mock import MagicMock

import pandas as pd

from src.core.factors.factor_cache import FactorFeatureCache, compute_df_signature


def _df(close=10.0, volume=100, n=5):
    df = MagicMock(spec=pd.DataFrame)
    df.empty = False
    df.__len__ = lambda self: n
    df.iloc = MagicMock()
    df.iloc.__getitem__ = lambda self, idx: MagicMock(
        get=lambda key, default=None: {
            "close": close,
            "volume": volume,
            "date": "2026-11-30",
        }.get(key, default)
    )
    return df


class TestComputeDfSignature(unittest.TestCase):
    def test_empty_df(self):
        self.assertEqual(compute_df_signature(None), "empty")
        self.assertEqual(compute_df_signature(pd.DataFrame()), "empty")

    def test_real_dataframe_stable_and_sensitive(self):
        df = pd.DataFrame(
            {"close": [10.0] * 5, "volume": [100] * 5, "date": ["d"] * 5}
        )
        sig1 = compute_df_signature(df)
        self.assertEqual(compute_df_signature(df), sig1)

        df_changed = df.copy()
        df_changed.loc[df_changed.index[-1], "close"] = 11.0
        self.assertNotEqual(compute_df_signature(df_changed), sig1)


class TestFactorFeatureCache(unittest.TestCase):
    def test_hit_same_signature(self):
        cache = FactorFeatureCache(max_size=8)
        calls = []
        df = _df()

        def compute(frame):
            calls.append(1)
            return {"rsi": 55.0}

        self.assertEqual(cache.get_or_compute("p1", df, compute), {"rsi": 55.0})
        self.assertEqual(cache.get_or_compute("p1", df, compute), {"rsi": 55.0})
        self.assertEqual(len(calls), 1)  # 第二次命中缓存

    def test_different_provider_or_code_recomputes(self):
        cache = FactorFeatureCache(max_size=8)
        df = _df()
        self.assertEqual(
            cache.get_or_compute("p1", df, lambda f: {"a": 1}), {"a": 1}
        )
        self.assertEqual(
            cache.get_or_compute("p2", df, lambda f: {"b": 2}), {"b": 2}
        )
        self.assertEqual(
            cache.get_or_compute("p1", df, lambda f: {"c": 3}, stock_code="600519"),
            {"c": 3},
        )

    def test_empty_df_bypasses_cache(self):
        cache = FactorFeatureCache(max_size=8)
        marker = {"count": 0}

        def compute(frame):
            marker["count"] += 1
            return {"x": marker["count"]}

        self.assertEqual(cache.get_or_compute("p", None, compute), {"x": 1})
        self.assertEqual(cache.get_or_compute("p", None, compute), {"x": 2})

    def test_none_result_not_cached(self):
        # 标准契约：None 不缓存 → 每次重算（原实现会缓存 None）
        cache = FactorFeatureCache(max_size=8)
        df = _df()
        marker = {"count": 0}

        def compute(frame):
            marker["count"] += 1
            return None

        self.assertIsNone(cache.get_or_compute("p", df, compute))
        self.assertIsNone(cache.get_or_compute("p", df, compute))
        self.assertEqual(marker["count"], 2)

    def test_max_size_eviction(self):
        cache = FactorFeatureCache(max_size=2)
        df = _df()
        cache.get_or_compute("p", df, lambda f: {"v": 1}, stock_code="c1")
        cache.get_or_compute("p", df, lambda f: {"v": 2}, stock_code="c2")
        cache.get_or_compute("p", df, lambda f: {"v": 3}, stock_code="c3")
        # 超容量后仍能正确计算（淘汰不破坏正确性）
        self.assertEqual(
            cache.get_or_compute("p", df, lambda f: {"v": 4}, stock_code="c4"),
            {"v": 4},
        )

    def test_clear(self):
        cache = FactorFeatureCache(max_size=8)
        df = _df()
        cache.get_or_compute("p", df, lambda f: {"v": 1})
        cache.clear()
        marker = {"count": 0}

        def compute(frame):
            marker["count"] += 1
            return {"v": 2}

        cache.get_or_compute("p", df, compute)
        self.assertEqual(marker["count"], 1)  # 清空后重算


if __name__ == "__main__":
    unittest.main()
