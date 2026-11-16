# -*- coding: utf-8 -*-
"""盘后信号统计台账调度服务单元测试。"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pandas as pd

from src.config import Config
from src.services import signal_stats_service
from src.services.intraday_execution_service import _cn_now
from src.services.signal_stats_service import INTRADAY_SIGNAL_STATS_ENABLED_ENV, SignalStatsService
from src.storage import DatabaseManager, IntradayExecutionSignalRecord


def _rising_df(day: date) -> pd.DataFrame:
    rows, prev = [], 10.0
    for i in range(8):
        close = 10.0 * (1.01 ** i)
        rows.append({
            "date": datetime.combine(day, time(10, 0)) + timedelta(minutes=i),
            "open": prev, "high": max(prev, close) * 1.0002,
            "low": min(prev, close) * 0.9998, "close": close, "volume": 1.0,
        })
        prev = close
    return pd.DataFrame(rows)


class SignalStatsServiceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.td_path = Path(self.tmp.name)
        os.environ["DATABASE_PATH"] = str(self.td_path / "s.db")
        os.environ.pop(INTRADAY_SIGNAL_STATS_ENABLED_ENV, None)
        Config.reset_instance()
        DatabaseManager.reset_instance()
        self.db = DatabaseManager.get_instance()

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        os.environ.pop("DATABASE_PATH", None)
        os.environ.pop(INTRADAY_SIGNAL_STATS_ENABLED_ENV, None)
        self.tmp.cleanup()

    def test_is_enabled_env_toggle(self) -> None:
        self.assertFalse(SignalStatsService.is_enabled())
        os.environ[INTRADAY_SIGNAL_STATS_ENABLED_ENV] = "true"
        self.assertTrue(SignalStatsService.is_enabled())
        os.environ[INTRADAY_SIGNAL_STATS_ENABLED_ENV] = "false"
        self.assertFalse(SignalStatsService.is_enabled())

    def test_should_run_now_window_and_dedup(self) -> None:
        last_run = self.td_path / "last_run.txt"
        service = SignalStatsService(last_run_path=last_run)
        friday_after = datetime(2026, 8, 14, 16, 0)
        ok, reason = service.should_run_now(friday_after)
        self.assertTrue(ok)
        self.assertEqual(reason, "after_close")
        # 非交易时段/周六/已生成
        self.assertEqual(service.should_run_now(datetime(2026, 8, 14, 10, 0))[0], False)
        self.assertEqual(service.should_run_now(datetime(2026, 8, 15, 16, 0))[0], False)
        last_run.write_text("2026-08-14", encoding="utf-8")
        ok, reason = service.should_run_now(friday_after)
        self.assertFalse(ok)
        self.assertEqual(reason, "already_run")

    def test_run_daily_writes_stats_and_marker(self) -> None:
        day = _cn_now().date()
        with self.db.get_session() as session:
            session.add(IntradayExecutionSignalRecord(
                code="600519", name="贵州茅台", market="cn", signal_type="entry_buy",
                action="buy", score=80.0, current_price=10.0, trade_date=day,
                created_at=datetime.combine(day, time(10, 2))))
            session.commit()
        out_json = self.td_path / "stats.json"
        last_run = self.td_path / "last_run.txt"
        service = SignalStatsService(days=2, notify=False, out_path=out_json,
                                     last_run_path=last_run,
                                     df_provider=lambda c, d: _rising_df(day))
        stats = service.run_daily()
        self.assertEqual(stats["evaluated"], 1)
        self.assertTrue(out_json.is_file())
        self.assertEqual(last_run.read_text(encoding="utf-8").strip(), day.isoformat())
        self.assertEqual(json.loads(out_json.read_text(encoding="utf-8"))["evaluated"], 1)

    def test_scheduler_thread_starts(self) -> None:
        service = SignalStatsService(last_run_path=self.td_path / "last_run.txt")
        # 本用例只验证线程属性：显式挡掉 run_daily，避免真实任务写库/写报表
        service.should_run_now = lambda *args, **kwargs: (False, "outside_window")
        stop = threading.Event()

        def _sleep(_seconds: float) -> None:
            stop.wait(5)
            raise KeyboardInterrupt          # 让 while True 循环 return，线程不跨用例存活

        with mock.patch.object(signal_stats_service, "time", SimpleNamespace(sleep=_sleep)):
            thread = service.start_background_scheduler(interval_seconds=1)
            self.assertTrue(thread.is_alive())
            self.assertTrue(thread.daemon)
            stop.set()
            thread.join(timeout=5)
        # 守护线程若跨用例存活，会在下一个用例里打开被删的台账库并锁住临时目录
        self.assertFalse(thread.is_alive())


if __name__ == "__main__":
    unittest.main()
