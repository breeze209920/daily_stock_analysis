# -*- coding: utf-8 -*-
"""公共池 + 个人绑定：读写语义与新鲜度判定。"""

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from src.services import stock_pool


class StockPoolTests(unittest.TestCase):
    def setUp(self):
        fd, self.db = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        stock_pool.ensure_schema(self.db)
        # 台账已独立成库：预测相关读取走 KRONOS_NEXT_DAY_LEDGER_PATH（见 _read_latest_forecast）
        fd_led, self.ledger_db = tempfile.mkstemp(suffix=".db")
        os.close(fd_led)
        self._prev_ledger_env = os.environ.get("KRONOS_NEXT_DAY_LEDGER_PATH")
        os.environ["KRONOS_NEXT_DAY_LEDGER_PATH"] = self.ledger_db

    def tearDown(self):
        for path in (self.db, self.ledger_db):
            for suffix in ("", "-wal", "-shm"):
                try:
                    os.remove(path + suffix)
                except OSError:
                    pass
        if self._prev_ledger_env is None:
            os.environ.pop("KRONOS_NEXT_DAY_LEDGER_PATH", None)
        else:
            os.environ["KRONOS_NEXT_DAY_LEDGER_PATH"] = self._prev_ledger_env

    def test_pool_is_global_and_user_agnostic(self):
        stock_pool.upsert_stock(
            "600519",
            name="贵州茅台",
            payload={"close": 1286.0},
            data_ts="2026-10-14T07:00:00+00:00",
            db_path=self.db,
        )
        row = stock_pool.get_stock("600519", db_path=self.db)
        self.assertEqual(row["name"], "贵州茅台")
        self.assertEqual(row["payload"]["close"], 1286.0)

    def test_upsert_is_idempotent_and_keeps_latest(self):
        stock_pool.upsert_stock("000001", name="平安银行", payload={"v": 1}, db_path=self.db)
        stock_pool.upsert_stock("000001", payload={"v": 2}, db_path=self.db)
        self.assertEqual(stock_pool.pool_size(db_path=self.db), 1)
        row = stock_pool.get_stock("000001", db_path=self.db)
        self.assertEqual(row["payload"]["v"], 2)
        self.assertEqual(row["name"], "平安银行")

    def test_analysis_payload_keeps_only_successful_result_fields(self):
        class _Result:
            success = True
            current_price = 1286.5
            change_pct = 1.25
            trend_prediction = "bull"
            operation_advice = "hold"

        self.assertEqual(
            stock_pool.analysis_payload_from_result(_Result()),
            {
                "current_price": 1286.5,
                "change_percent": 1.25,
                "trend_prediction": "bull",
                "operation_advice": "hold",
            },
        )

    def test_analysis_payload_is_empty_for_failed_or_missing_result(self):
        class _Failed:
            success = False
            current_price = 10.0
            change_pct = -1.0
            trend_prediction = "sideways"
            operation_advice = "hold"

        self.assertEqual(stock_pool.analysis_payload_from_result(_Failed()), {})
        self.assertEqual(stock_pool.analysis_payload_from_result(None), {})

    def test_lazy_binding_only_when_searched(self):
        self.assertEqual(stock_pool.list_user_bindings(7, db_path=self.db), [])
        stock_pool.upsert_stock("600519", name="贵州茅台", db_path=self.db)
        self.assertEqual(stock_pool.list_user_bindings(7, db_path=self.db), [])
        stock_pool.bind_user_stock(7, "600519", db_path=self.db)
        stock_pool.bind_user_stock(7, "600519", source="again", db_path=self.db)
        self.assertEqual(stock_pool.list_user_bindings(7, db_path=self.db), ["600519"])
        self.assertEqual(stock_pool.list_user_bindings(8, db_path=self.db), [])

    def test_staleness_uses_threshold(self):
        now = datetime(2026, 10, 14, 8, 0, tzinfo=timezone.utc)
        fresh = (now - timedelta(seconds=30)).isoformat(timespec="seconds")
        old = (now - timedelta(seconds=600)).isoformat(timespec="seconds")
        stock_pool.upsert_stock("600000", data_ts=fresh, db_path=self.db)
        stock_pool.upsert_stock("600001", data_ts=old, db_path=self.db)
        self.assertFalse(stock_pool.is_stale("600000", ttl_seconds=60, now=now, db_path=self.db))
        self.assertTrue(stock_pool.is_stale("600001", ttl_seconds=60, now=now, db_path=self.db))
        self.assertTrue(stock_pool.is_stale("999999", ttl_seconds=60, now=now, db_path=self.db))


    def test_readonly_read_never_creates_schema(self):
        # 请求热路径用的只读读取：全新库（未建表）下必须返回 None，且不得创建任何表
        fd, fresh = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            self.assertIsNone(stock_pool.get_stock_readonly("600519", db_path=fresh))
            conn = stock_pool._connect(fresh)
            names = [r[0] for r in conn.execute("select name from sqlite_master where type='table'")]
            conn.close()
            self.assertEqual(names, [])
        finally:
            for suffix in ("", "-wal", "-shm"):
                try:
                    os.remove(fresh + suffix)
                except OSError:
                    pass


    def test_month_forecast_is_shared_and_keyed_by_base_date(self):
        stock_pool.upsert_month_forecast(
            "600519", base_date="2026-10-14", payload={"m1_close": 1300.0}, db_path=self.db
        )
        stock_pool.upsert_month_forecast(
            "600519", base_date="2026-10-15", payload={"m1_close": 1310.0}, db_path=self.db
        )
        # 幂等：同 (code, base_date) 覆盖
        stock_pool.upsert_month_forecast(
            "600519", base_date="2026-10-15", payload={"m1_close": 1320.0}, db_path=self.db
        )
        latest = stock_pool.get_month_forecast_readonly("600519", db_path=self.db)
        self.assertEqual(latest["base_date"], "2026-10-15")
        self.assertEqual(latest["payload"]["m1_close"], 1320.0)
        exact = stock_pool.get_month_forecast_readonly(
            "600519", base_date="2026-10-14", db_path=self.db
        )
        self.assertEqual(exact["payload"]["m1_close"], 1300.0)

    def test_month_forecast_readonly_never_creates_schema(self):
        fd, fresh = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            self.assertIsNone(stock_pool.get_month_forecast_readonly("600519", db_path=fresh))
            conn = stock_pool._connect(fresh)
            names = [r[0] for r in conn.execute("select name from sqlite_master where type='table'")]
            conn.close()
            self.assertEqual(names, [])
        finally:
            for suffix in ("", "-wal", "-shm"):
                try:
                    os.remove(fresh + suffix)
                except OSError:
                    pass


    def test_snapshot_aligns_pool_quote_and_latest_forecast(self):
        stock_pool.upsert_stock(
            "600519",
            name="贵州茅台",
            payload={"price": 1286.0},
            data_ts="2026-10-14T07:00:00+00:00",
            db_path=self.db,
        )
        # 生产台账**没有 grade 列**（53 列，实测）：这里故意不带 grade，
        # 旧实现把它写死在 SELECT 里，即使同库也查不出来（线上静默 fail-open 的根因之一）。
        conn = stock_pool._connect(self.ledger_db)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS next_day_forecasts ("
            "stock_code TEXT, target_date TEXT, anchor_close REAL, pred_open REAL, "
            "pred_high REAL, pred_low REAL, pred_close REAL, actual_open REAL, "
            "actual_high REAL, actual_low REAL, actual_close REAL, dev_close_pct REAL)"
        )
        conn.execute(
            "INSERT INTO next_day_forecasts VALUES ('600519','2026-10-15',1286.0,1280.0,1300.0,1270.0,1290.0,"
            "NULL,NULL,NULL,NULL,NULL)"
        )
        conn.commit()
        conn.close()

        snap = stock_pool.get_stock_snapshot_readonly("600519", db_path=self.db)
        self.assertEqual(snap["quote"]["name"], "贵州茅台")
        self.assertEqual(snap["forecast"]["target_date"], "2026-10-15")
        self.assertEqual(snap["forecast"]["pred_close"], 1290.0)
        # 形状稳定：台账里没有的列以 None 补位，消费方无需改
        self.assertIsNone(snap["forecast"]["grade"])

    def test_snapshot_forecast_ignores_forecast_table_inside_pool_db(self):
        """回归：预测**只能**来自台账库——池库里就算有人建了同名表也不该被当成台账。"""
        stock_pool.upsert_stock("600519", name="贵州茅台", payload={"price": 1286.0}, db_path=self.db)
        conn = stock_pool._connect(self.db)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS next_day_forecasts ("
            "stock_code TEXT, target_date TEXT, pred_open REAL, pred_close REAL)"
        )
        conn.execute("INSERT INTO next_day_forecasts VALUES ('600519','2026-10-15',10.0,11.0)")
        conn.commit()
        conn.close()

        snap = stock_pool.get_stock_snapshot_readonly("600519", db_path=self.db)
        self.assertIsNone(snap["forecast"])

    def test_snapshot_is_safe_on_empty_database(self):
        fd, fresh = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            snap = stock_pool.get_stock_snapshot_readonly("600519", db_path=fresh)
            self.assertIsNone(snap["quote"])
            self.assertIsNone(snap["forecast"])
        finally:
            for suffix in ("", "-wal", "-shm"):
                try:
                    os.remove(fresh + suffix)
                except OSError:
                    pass


    def test_predicted_up_day_reads_the_latest_forecast(self):
        conn = stock_pool._connect(self.ledger_db)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS next_day_forecasts ("
            "stock_code TEXT, target_date TEXT, pred_open REAL, pred_close REAL)"
        )
        conn.execute("INSERT INTO next_day_forecasts VALUES ('600519','2026-10-14',10.0,9.5)")
        conn.execute("INSERT INTO next_day_forecasts VALUES ('600519','2026-10-15',10.0,10.6)")
        conn.execute("INSERT INTO next_day_forecasts VALUES ('000001','2026-10-15',10.0,9.8)")
        conn.commit()
        conn.close()
        # 取最近一条（10-15 收阳）
        self.assertTrue(stock_pool.is_predicted_up_day("600519", db_path=self.db))
        # 收阴
        self.assertFalse(stock_pool.is_predicted_up_day("000001", db_path=self.db))
        # 台账无该票
        self.assertIsNone(stock_pool.is_predicted_up_day("999999", db_path=self.db))
        # 空台账安全（台账库缺表/缺文件一律按 None，fail-open）
        fd, fresh = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        prev = os.environ.get("KRONOS_NEXT_DAY_LEDGER_PATH")
        os.environ["KRONOS_NEXT_DAY_LEDGER_PATH"] = fresh
        try:
            self.assertIsNone(stock_pool.is_predicted_up_day("600519", db_path=fresh))
        finally:
            if prev is None:
                os.environ.pop("KRONOS_NEXT_DAY_LEDGER_PATH", None)
            else:
                os.environ["KRONOS_NEXT_DAY_LEDGER_PATH"] = prev
            for suffix in ("", "-wal", "-shm"):
                try:
                    os.remove(fresh + suffix)
                except OSError:
                    pass


if __name__ == "__main__":
    unittest.main()
