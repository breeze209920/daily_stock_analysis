# -*- coding: utf-8 -*-
"""公共池后台刷新器：新鲜度触发 / 单飞 / 写回 / 失败隔离。"""

import os
import tempfile
import threading
import unittest
from datetime import datetime, timezone

from src.services import stock_pool, stock_pool_refresher


def _ok_result():
    return {
        "name": "贵州茅台",
        "payload": {"close": 1286.0},
        "data_ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


class StockPoolRefresherTests(unittest.TestCase):
    def setUp(self):
        fd, self.db = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        stock_pool.ensure_schema(self.db)
        stock_pool_refresher.reset_for_tests()

    def tearDown(self):
        stock_pool_refresher.wait_all()
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(self.db + suffix)
            except OSError:
                pass

    def test_fresh_data_is_not_refreshed(self):
        stock_pool.upsert_stock(
            "600519",
            data_ts=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            db_path=self.db,
        )
        calls = []
        submitted = stock_pool_refresher.refresh_if_stale(
            "600519", lambda c: calls.append(c), ttl_seconds=600, db_path=self.db
        )
        self.assertFalse(submitted)
        self.assertEqual(calls, [])
        self.assertEqual(stock_pool_refresher.stats()["skipped_fresh"], 1)

    def test_same_code_is_submitted_only_once(self):
        calls = []
        release = threading.Event()

        def runner(code):
            calls.append(code)
            release.wait(5)
            return _ok_result()

        first = stock_pool_refresher.refresh_if_stale("600519", runner, ttl_seconds=0, db_path=self.db)
        second = stock_pool_refresher.refresh_if_stale("600519", runner, ttl_seconds=0, db_path=self.db)
        self.assertTrue(first)
        self.assertFalse(second)
        self.assertEqual(stock_pool_refresher.stats()["skipped_inflight"], 1)
        release.set()
        stock_pool_refresher.wait_all()
        self.assertEqual(calls, ["600519"])
        row = stock_pool.get_stock("600519", db_path=self.db)
        self.assertEqual(row["name"], "贵州茅台")
        self.assertEqual(row["payload"]["close"], 1286.0)
        self.assertEqual(stock_pool_refresher.stats()["done"], 1)

    def test_failed_runner_does_not_break_pool(self):
        def boom(code):
            raise RuntimeError("upstream down")

        stock_pool_refresher.refresh_if_stale("000001", boom, ttl_seconds=0, db_path=self.db)
        stock_pool_refresher.wait_all()
        self.assertEqual(stock_pool_refresher.stats()["failed"], 1)
        self.assertIsNone(stock_pool.get_stock("000001", db_path=self.db)["payload"])


if __name__ == "__main__":
    unittest.main()
