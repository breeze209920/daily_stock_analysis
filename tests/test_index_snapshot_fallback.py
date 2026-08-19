# -*- coding: utf-8 -*-
"""指数快照兜底（live 全源失败 → 72h 内本地快照）单元测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from data_provider.base import DataFetcherManager

_CN = datetime.now().astimezone()


class _EmptyFetcher:
    name = "AkshareFetcher"
    priority = 1

    def get_main_indices(self, region="cn"):
        return None

    def get_market_stats(self):
        return {}


class _RowsFetcher(_EmptyFetcher):
    def __init__(self, rows):
        self.rows = rows

    def get_main_indices(self, region="cn"):
        return [dict(r) for r in self.rows]


_INDICES = [
    {"code": "000001", "name": "上证指数", "current": 3927.17,
     "change": 0.0, "change_pct": 0.0, "open": 3900.0, "high": 3930.0,
     "low": 3890.0, "prev_close": 3927.0, "volume": 0, "amount": 0,
     "amplitude": 0.0},
]


def _manager(fetcher):
    m = DataFetcherManager.__new__(DataFetcherManager)
    m._fetchers = [fetcher]
    m._get_tickflow_fetcher = lambda: None
    return m


def _write_snapshot(path: Path, rows, *, age_hours: float = 0.0):
    fetched_at = (datetime.now() - timedelta(hours=age_hours)).isoformat(timespec="seconds")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "fetched_at": fetched_at,
        "regions": {"cn": [dict(r) for r in rows]},
    }, ensure_ascii=False), encoding="utf-8")


class IndexSnapshotFallbackTestCase(unittest.TestCase):
    def setUp(self):
        DataFetcherManager.clear_main_indices_cache_for_tests()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.snapshot_path = Path(self._tmp.name) / "main_indices_snapshot.json"
        patcher = patch.object(
            DataFetcherManager,
            "_main_indices_snapshot_path",
            self.snapshot_path,
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self._session_patcher = patch(
            "data_provider.base._cn_is_trading_session", return_value=False
        )
        self._session_patcher.start()
        self.addCleanup(self._session_patcher.stop)

    def test_fallback_returns_tagged_snapshot_when_all_providers_fail(self):
        _write_snapshot(self.snapshot_path, _INDICES)
        manager = _manager(_EmptyFetcher())

        rows = manager.get_main_indices(region="cn")

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "上证指数")
        self.assertEqual(rows[0]["source"], "snapshot")
        self.assertIn("fetched_at", rows[0])

    def test_stale_snapshot_rejected(self):
        _write_snapshot(self.snapshot_path, _INDICES, age_hours=100.0)
        manager = _manager(_EmptyFetcher())
        self.assertEqual(manager.get_main_indices(region="cn"), [])

    def test_live_success_writes_through_snapshot(self):
        manager = _manager(_RowsFetcher(_INDICES))
        rows = manager.get_main_indices(region="cn")
        self.assertEqual(rows[0].get("source", "live"), "live")
        self.assertTrue(self.snapshot_path.is_file())

        # 缓存清空 + 数据源全失败 → 走快照兜底
        DataFetcherManager.clear_main_indices_cache_for_tests()
        fallback = _manager(_EmptyFetcher()).get_main_indices(region="cn")
        self.assertEqual(fallback[0]["source"], "snapshot")

    def test_live_success_filters_degenerate_rows(self):
        # provider 混入仅 code 的退化行：返回只保留完整行，快照写入也只落完整行
        mixed = [
            dict(_INDICES[0]),
            {"code": "000001"},
            {"code": "399001", "name": "深证成指"},
        ]
        manager = _manager(_RowsFetcher(mixed))
        rows = manager.get_main_indices(region="cn")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "上证指数")

        saved = json.loads(self.snapshot_path.read_text(encoding="utf-8"))
        saved_rows = saved["regions"]["cn"]
        self.assertEqual(len(saved_rows), 1)
        self.assertEqual(saved_rows[0]["name"], "上证指数")

    def test_snapshot_all_degenerate_rejected(self):
        # 快照全为退化行 → 视为无快照（返回空，避免 MarketIndex 组装崩溃）
        _write_snapshot(self.snapshot_path, [{"code": "000001"}])
        manager = _manager(_EmptyFetcher())
        self.assertEqual(manager.get_main_indices(region="cn"), [])

    def test_snapshot_mixed_filters_degenerate_rows(self):
        _write_snapshot(self.snapshot_path, [
            dict(_INDICES[0]),
            {"code": "399001"},
        ])
        manager = _manager(_EmptyFetcher())
        rows = manager.get_main_indices(region="cn")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "上证指数")
        self.assertEqual(rows[0]["source"], "snapshot")

    def test_snapshot_fallback_cached_with_ttl(self):
        _write_snapshot(self.snapshot_path, _INDICES)
        manager = _manager(_EmptyFetcher())
        first = manager.get_main_indices(region="cn")
        second = manager.get_main_indices(region="cn")
        self.assertEqual(first, second)
        # 兜底结果同样进入本地缓存，避免失败风暴


class BuildIndicesBlockSnapshotNoteTestCase(unittest.TestCase):
    def _make_ma(self):
        from src.market_analyzer import MarketAnalyzer
        ma = MarketAnalyzer.__new__(MarketAnalyzer)
        ma.region = "cn"
        ma.config = SimpleNamespace(
            report_language="zh", market_review_color_scheme="green_up"
        )
        return ma

    def test_snapshot_note_appended(self):
        from src.market_analyzer import MarketIndex, MarketOverview
        ma = self._make_ma()
        overview = MarketOverview(
            date="2026-08-14",
            indices=[MarketIndex(code="000001", name="上证指数", current=3927.17)],
            index_source="snapshot",
            index_fetched_at="2026-08-14T15:10:00",
        )
        block = ma._build_indices_block(overview)
        self.assertIn("| 上证指数 |", block)
        self.assertIn("本地快照", block)
        self.assertIn("2026-08-14T15:10:00", block)

    def test_live_block_no_note(self):
        from src.market_analyzer import MarketIndex, MarketOverview
        ma = self._make_ma()
        overview = MarketOverview(
            date="2026-08-14",
            indices=[MarketIndex(code="000001", name="上证指数", current=3927.17)],
            index_source="live",
        )
        block = ma._build_indices_block(overview)
        self.assertNotIn("本地快照", block)


class GetMainIndicesDegenerateRowsTestCase(unittest.TestCase):
    def test_degenerate_rows_skipped_without_crash(self):
        from src.market_analyzer import MarketAnalyzer
        ma = MarketAnalyzer.__new__(MarketAnalyzer)
        ma.region = "cn"
        ma.data_manager = SimpleNamespace(get_main_indices=lambda region: [
            dict(_INDICES[0]),
            {"code": "000001"},  # 退化行：缺 name/current
        ])
        indices = ma._get_main_indices()
        self.assertEqual(len(indices), 1)
        self.assertEqual(indices[0].name, "上证指数")
        self.assertEqual(indices[0].current, 3927.17)


if __name__ == "__main__":
    unittest.main()
