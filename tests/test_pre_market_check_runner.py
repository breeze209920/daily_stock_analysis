# -*- coding: utf-8 -*-
"""开盘前预检后台任务单元测试。"""

from __future__ import annotations

import importlib.util
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

_SCRIPT = Path(__file__).resolve().parent.parent / "src" / "services" / "pre_market_check_runner.py"
_SPEC = importlib.util.spec_from_file_location("pre_market_check_runner", _SCRIPT)
assert _SPEC and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)


class PreMarketCheckRunnerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.old_env = os.environ.get("PRE_MARKET_CHECK_ENABLED")
        os.environ.pop("PRE_MARKET_CHECK_ENABLED", None)
        self.td = tempfile.TemporaryDirectory()
        self.dir = Path(self.td.name)

    def tearDown(self) -> None:
        if self.old_env is None:
            os.environ.pop("PRE_MARKET_CHECK_ENABLED", None)
        else:
            os.environ["PRE_MARKET_CHECK_ENABLED"] = self.old_env
        self.td.cleanup()

    # --- 窗口判断 ---
    def test_window_inclusive_bounds(self) -> None:
        self.assertTrue(_MOD._in_pre_market_window(datetime(2026, 8, 17, 8, 45, 0)))
        self.assertTrue(_MOD._in_pre_market_window(datetime(2026, 8, 17, 9, 20, 0)))
        self.assertTrue(_MOD._in_pre_market_window(datetime(2026, 8, 17, 9, 0, 0)))

    def test_window_outside(self) -> None:
        self.assertFalse(_MOD._in_pre_market_window(datetime(2026, 8, 17, 8, 44, 59)))
        self.assertFalse(_MOD._in_pre_market_window(datetime(2026, 8, 17, 9, 20, 1)))
        self.assertFalse(_MOD._in_pre_market_window(datetime(2026, 8, 17, 14, 0, 0)))

    # --- 开关 ---
    def test_build_default_enabled(self) -> None:
        tasks = _MOD.build_pre_market_check_background_tasks(object())
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["name"], "pre_market_check")
        self.assertGreaterEqual(tasks[0]["interval_seconds"], 30)
        self.assertFalse(tasks[0]["run_immediately"])

    def test_build_disabled(self) -> None:
        os.environ["PRE_MARKET_CHECK_ENABLED"] = "false"
        tasks = _MOD.build_pre_market_check_background_tasks(object())
        self.assertEqual(tasks, [])

    # --- 定时执行 ---
    def _schedule_at(self, when: datetime, *, trading: bool = True) -> None:
        patcher_now = patch.object(_MOD, "_cn_now", return_value=when)
        patcher_day = patch.object(_MOD, "_is_trading_day", return_value=trading)
        patcher_now.start()
        patcher_day.start()
        self.addCleanup(patcher_now.stop)
        self.addCleanup(patcher_day.stop)

    def test_scheduled_skips_outside_window(self) -> None:
        self._schedule_at(datetime(2026, 8, 17, 9, 30, 0))  # 已开盘
        state = {"last_push_date": None}
        with patch.object(_MOD, "run_pre_market_check_once") as mock_run:
            _MOD._run_scheduled_check(state)
        mock_run.assert_not_called()
        self.assertIsNone(state["last_push_date"])

    def test_scheduled_skips_non_trading_day(self) -> None:
        self._schedule_at(datetime(2026, 8, 15, 9, 0, 0), trading=False)  # 周六
        state = {"last_push_date": None}
        with patch.object(_MOD, "run_pre_market_check_once") as mock_run:
            _MOD._run_scheduled_check(state)
        mock_run.assert_not_called()

    def test_scheduled_alerts_on_warn(self) -> None:
        self._schedule_at(datetime(2026, 8, 17, 9, 0, 0))
        state = {"last_push_date": None}
        result = {
            "generated_at": "2026-08-17T09:00:00",
            "counts": {"ok": 6, "warn": 1, "fail": 0},
            "need_alert": True,
            "checks": [],
            "text": "存在警告",
        }
        with patch.object(_MOD, "run_pre_market_check_once", return_value=result), \
                patch.object(_MOD, "_push_alert", return_value=True) as mock_push, \
                patch.object(_MOD, "DEFAULT_OUT", self.dir / "latest.json"):
            _MOD._run_scheduled_check(state)
        mock_push.assert_called_once()
        self.assertEqual(state["last_push_date"], datetime(2026, 8, 17, 9, 0, 0).date())
        # 落盘
        self.assertTrue((self.dir / "latest.json").exists())

    def test_scheduled_silent_when_all_green(self) -> None:
        self._schedule_at(datetime(2026, 8, 17, 9, 0, 0))
        state = {"last_push_date": None}
        result = {
            "generated_at": "2026-08-17T09:00:00",
            "counts": {"ok": 7, "warn": 0, "fail": 0},
            "need_alert": False,
            "checks": [],
            "text": "可开盘",
        }
        with patch.object(_MOD, "run_pre_market_check_once", return_value=result), \
                patch.object(_MOD, "_push_alert") as mock_push, \
                patch.object(_MOD, "DEFAULT_OUT", self.dir / "latest.json"):
            _MOD._run_scheduled_check(state)
        mock_push.assert_not_called()
        self.assertEqual(state["last_push_date"], datetime(2026, 8, 17, 9, 0, 0).date())

    def test_scheduled_dedupes_same_day(self) -> None:
        self._schedule_at(datetime(2026, 8, 17, 9, 0, 0))
        state = {"last_push_date": datetime(2026, 8, 17, 9, 0, 0).date()}
        with patch.object(_MOD, "run_pre_market_check_once") as mock_run:
            _MOD._run_scheduled_check(state)
        mock_run.assert_not_called()

    def test_scheduled_runs_next_day(self) -> None:
        self._schedule_at(datetime(2026, 8, 18, 9, 0, 0))
        state = {"last_push_date": datetime(2026, 8, 17).date()}
        result = {
            "generated_at": "2026-08-18T09:00:00",
            "counts": {"ok": 7, "warn": 0, "fail": 0},
            "need_alert": False,
            "checks": [],
            "text": "可开盘",
        }
        with patch.object(_MOD, "run_pre_market_check_once", return_value=result), \
                patch.object(_MOD, "_push_alert"), \
                patch.object(_MOD, "DEFAULT_OUT", self.dir / "latest.json"):
            _MOD._run_scheduled_check(state)
        self.assertEqual(state["last_push_date"], datetime(2026, 8, 18).date())

    # --- 真实预检集成 ---
    def test_run_once_real_paths(self) -> None:
        result = _MOD.run_pre_market_check_once()
        self.assertIn("generated_at", result)
        self.assertIn("counts", result)
        self.assertIn("checks", result)
        self.assertIn("text", result)
        self.assertGreaterEqual(len(result["checks"]), 7)
        self.assertEqual(
            result["counts"]["ok"] + result["counts"]["warn"] + result["counts"]["fail"],
            len(result["checks"]),
        )

    def test_run_once_with_review_adds_review_check(self) -> None:
        result = _MOD.run_pre_market_check_once(with_review=True)
        names = [c["name"] for c in result["checks"]]
        self.assertIn("信号复盘", names)
        self.assertEqual(len(result["checks"]), len(
            _MOD.run_pre_market_check_once()["checks"]) + 1)

    def test_scheduled_with_review_flag_passed(self) -> None:
        self._schedule_at(datetime(2026, 8, 17, 9, 0, 0))
        state = {"last_push_date": None}
        result = {
            "generated_at": "2026-08-17T09:00:00",
            "counts": {"ok": 8, "warn": 0, "fail": 0},
            "need_alert": False,
            "checks": [],
            "text": "可开盘",
        }
        with patch.object(_MOD, "run_pre_market_check_once",
                          return_value=result) as mock_run, \
                patch.object(_MOD, "_push_alert"), \
                patch.object(_MOD, "DEFAULT_OUT", self.dir / "latest.json"):
            _MOD._run_scheduled_check(state, with_review=True)
        self.assertEqual(mock_run.call_args.kwargs.get("with_review"), True)

    def test_build_review_flag_env(self) -> None:
        # 默认 review 开启；显式关闭仅影响任务内部行为（不影响注册）
        os.environ["PRE_MARKET_CHECK_REVIEW"] = "false"
        tasks = _MOD.build_pre_market_check_background_tasks(object())
        self.assertEqual(len(tasks), 1)
        # 默认开启时闭包传入 with_review=True，需 mock _run_scheduled_check 验证
        os.environ.pop("PRE_MARKET_CHECK_REVIEW", None)
        with patch.object(_MOD, "_run_scheduled_check") as mock_sched:
            tasks2 = _MOD.build_pre_market_check_background_tasks(object())
            tasks2[0]["task"]()
            self.assertTrue(mock_sched.call_args.kwargs.get("with_review"))

    # --- 推送路由 ---
    def test_push_alert_uses_pre_market_check_route(self) -> None:
        service = MagicMock()
        service.send.return_value = True
        with patch("src.notification.get_notification_service",
                   return_value=service):
            ok = _MOD._push_alert({"text": "xxx", "checks": []})
        self.assertTrue(ok)
        kwargs = service.send.call_args.kwargs
        self.assertEqual(kwargs.get("route_type"), "pre_market_check")
        self.assertTrue(kwargs.get("email_send_to_all"))


if __name__ == "__main__":
    unittest.main()
