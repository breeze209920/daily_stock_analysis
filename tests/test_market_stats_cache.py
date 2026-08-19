# -*- coding: utf-8 -*-
"""全市场统计/主要指数本地缓存单测（缓解远端限流 + 开盘前预拉）。"""

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from data_provider.base import DataFetcherManager, _cn_is_trading_session

_CN = timezone(timedelta(hours=8))
STATS = {"up_count": 3000, "down_count": 1800, "flat_count": 500, "total_amount": 1.2e12}
INDICES = [{"code": "000001", "name": "上证指数", "current": 3450.0}]


class _CountingFetcher:
    def __init__(self, name, indices=None, stats=None):
        self.name = name
        self.priority = 1
        self.indices = indices
        self.stats = stats
        self.index_calls = 0
        self.stats_calls = 0

    def get_main_indices(self, region="cn"):
        self.index_calls += 1
        return self.indices

    def get_market_stats(self):
        self.stats_calls += 1
        return self.stats


def _manager(fetcher):
    """构造跳过 __init__ 的轻量管理器（与既有 fallback 测试同模式）。"""
    m = DataFetcherManager.__new__(DataFetcherManager)
    m._fetchers = [fetcher]
    m._get_tickflow_fetcher = lambda: None
    return m


class TestMarketStatsCache(unittest.TestCase):
    def setUp(self):
        DataFetcherManager.clear_market_stats_cache_for_tests()
        DataFetcherManager.clear_main_indices_cache_for_tests()
        # 指数快照写入路径隔离到临时目录，避免测试写真实 data/cache 文件
        self._snapshot_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._snapshot_dir.cleanup)
        snapshot_patcher = patch.object(
            DataFetcherManager,
            "_main_indices_snapshot_path",
            Path(self._snapshot_dir.name) / "main_indices_snapshot.json",
        )
        snapshot_patcher.start()
        self.addCleanup(snapshot_patcher.stop)
        # 口径对齐 hook 由 tests/test_market_stats_alignment.py 独立覆盖；
        # 此处 identity 屏蔽，保证缓存/预拉断言聚焦于缓存行为。
        self._align_patcher = patch(
            "src.services.market_stats_alignment.align_market_stats",
            side_effect=lambda data, **kwargs: data,
        )
        self._align_patcher.start()
        self.addCleanup(self._align_patcher.stop)

    @patch("data_provider.base._cn_is_trading_session", return_value=False)
    def test_stats_cached_within_idle_ttl(self, _mock_session):
        fetcher = _CountingFetcher("AkshareFetcher", stats=dict(STATS))
        manager = _manager(fetcher)

        first = manager.get_market_stats(purpose="market_review")
        second = manager.get_market_stats(purpose="screening")
        # 非交易时段：第二次命中本地缓存，不再触发远端数据源
        self.assertEqual(first, STATS)
        self.assertEqual(second, STATS)
        self.assertEqual(fetcher.stats_calls, 1)

    @patch("data_provider.base._cn_is_trading_session", return_value=True)
    def test_stats_refresh_within_trading_session(self, _mock_session):
        fetcher = _CountingFetcher("AkshareFetcher", stats=dict(STATS))
        manager = _manager(fetcher)

        manager.get_market_stats(purpose="a")
        # force_refresh 绕过缓存强制刷新（盘中需要最新数据时使用）
        manager.get_market_stats(purpose="b", force_refresh=True)
        self.assertEqual(fetcher.stats_calls, 2)

    @patch("data_provider.base._cn_is_trading_session", return_value=False)
    def test_stats_empty_result_short_ttl_and_cache_clear(self, _mock_session):
        fetcher = _CountingFetcher("AkshareFetcher", stats=None)
        manager = _manager(fetcher)

        self.assertEqual(manager.get_market_stats(purpose="x"), {})
        # 空结果也被防抖缓存（短 TTL），避免失败风暴
        self.assertEqual(manager.get_market_stats(purpose="y"), {})
        self.assertEqual(fetcher.stats_calls, 1)

        DataFetcherManager.clear_market_stats_cache_for_tests()
        self.assertEqual(manager.get_market_stats(purpose="z"), {})
        self.assertEqual(fetcher.stats_calls, 2)

    @patch("data_provider.base._cn_is_trading_session", return_value=False)
    def test_stats_empty_fallback_to_warehouse(self, _mock_session):
        # 实时源全挂且非交易时段：仓库兜底生效（stats_source=warehouse），
        # 与 §10.28/10.29 设计意图一致，不再返回裸空 dict。
        fetcher = _CountingFetcher("AkshareFetcher", stats=None)
        manager = _manager(fetcher)

        def _fallback(data, **kwargs):
            if not data:
                return {
                    "up_count": 2212, "down_count": 2593, "flat_count": 149,
                    "limit_up_count": 62, "limit_down_count": 15,
                    "total_amount": 20913.53, "stats_source": "warehouse",
                }
            return data

        with patch(
            "src.services.market_stats_alignment.align_market_stats",
            side_effect=_fallback,
        ):
            stats = manager.get_market_stats(purpose="warehouse_fallback")
        self.assertEqual(stats.get("stats_source"), "warehouse")
        self.assertEqual(stats.get("up_count"), 2212)

    @patch("data_provider.base._cn_is_trading_session", return_value=False)
    def test_stats_empty_no_warehouse_stays_empty(self, _mock_session):
        # 实时源与仓库均无数据：保持空 {}，消费方按缺数据降级，避免误报 0 家上涨。
        fetcher = _CountingFetcher("AkshareFetcher", stats=None)
        manager = _manager(fetcher)

        with patch(
            "src.services.market_stats_alignment.align_market_stats",
            side_effect=lambda data, **kwargs: {
                "stats_source": "live",
                "stats_consistency": "live_no_warehouse",
            },
        ):
            stats = manager.get_market_stats(purpose="no_warehouse_fallback")
        self.assertEqual(stats, {})

    @patch("data_provider.base._cn_is_trading_session", return_value=False)
    def test_indices_cached_per_region(self, _mock_session):
        fetcher = _CountingFetcher("AkshareFetcher", indices=[dict(INDICES[0])])
        manager = _manager(fetcher)

        self.assertEqual(manager.get_main_indices(region="cn"), INDICES)
        self.assertEqual(manager.get_main_indices(region="cn"), INDICES)
        self.assertEqual(fetcher.index_calls, 1)
        # 不同 region 使用独立缓存键
        self.assertEqual(manager.get_main_indices(region="us"), INDICES)
        self.assertEqual(fetcher.index_calls, 2)

        DataFetcherManager.clear_main_indices_cache_for_tests()
        self.assertEqual(manager.get_main_indices(region="cn"), INDICES)
        self.assertEqual(fetcher.index_calls, 3)

    @patch("data_provider.base._cn_is_trading_session", return_value=False)
    def test_warmup_market_snapshot_populates_both_caches(self, _mock_session):
        fetcher = _CountingFetcher("AkshareFetcher", stats=dict(STATS), indices=[dict(INDICES[0])])
        manager = _manager(fetcher)

        stats = manager.warmup_market_snapshot()
        self.assertEqual(stats, STATS)
        # 预拉后分析高峰直接命中缓存，不再打远端
        self.assertEqual(manager.get_market_stats(purpose="market_review"), STATS)
        self.assertEqual(manager.get_main_indices(region="cn"), INDICES)
        self.assertEqual(fetcher.stats_calls, 1)
        self.assertEqual(fetcher.index_calls, 1)


class TestCnTradingSessionDetector(unittest.TestCase):
    def test_weekend_and_boundaries(self):
        sat = datetime(2026, 8, 8, 10, 0, tzinfo=_CN)
        self.assertFalse(_cn_is_trading_session(sat))

        # 周五 09:15 起进入交易时段，15:05 收尾
        before = datetime(2026, 8, 7, 9, 14, tzinfo=_CN)
        self.assertFalse(_cn_is_trading_session(before))
        at_open = datetime(2026, 8, 7, 9, 15, tzinfo=_CN)
        self.assertTrue(_cn_is_trading_session(at_open))
        at_close = datetime(2026, 8, 7, 15, 5, tzinfo=_CN)
        self.assertTrue(_cn_is_trading_session(at_close))
        after_close = datetime(2026, 8, 7, 15, 6, tzinfo=_CN)
        self.assertFalse(_cn_is_trading_session(after_close))
        night = datetime(2026, 8, 7, 23, 0, tzinfo=_CN)
        self.assertFalse(_cn_is_trading_session(night))


if __name__ == "__main__":
    unittest.main()
