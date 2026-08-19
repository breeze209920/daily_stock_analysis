# -*- coding: utf-8 -*-
"""麻雀战法尾盘自动跑池调度单元测试。"""

from __future__ import annotations

import unittest
from datetime import datetime
from unittest.mock import patch

from src.services.sparrow_schedule import (
    _build_notification_text,
    run_sparrow_screen_scheduled,
)


def _completed_payload() -> dict:
    return {
        "status": "completed",
        "market_regime": {"label": "震荡偏弱", "position": "轻仓操作"},
        "final_stocks": [
            {
                "code": "600000",
                "name": "测试股",
                "sparrow": {
                    "signal": "buy",
                    "trade_card": {
                        "buy_price_low": 10.99,
                        "buy_price_high": 11.11,
                        "take_profit_price": 11.31,
                        "take_profit_pct": 2.0,
                        "stop_loss_price": 11.05,
                    },
                },
            }
        ],
    }


class NotificationTextTestCase(unittest.TestCase):
    def test_text_includes_regime_and_trade_card(self) -> None:
        text = _build_notification_text(_completed_payload())
        self.assertIn("震荡偏弱", text)
        self.assertIn("测试股", text)
        self.assertIn("买入区间 10.99~11.11", text)
        self.assertIn("止盈 11.31（+2.0%）", text)
        self.assertIn("止损 11.05", text)
        self.assertIn("小利即走", text)

    def test_empty_candidates_keeps_discipline(self) -> None:
        text = _build_notification_text({"market_regime": {"label": "极差普跌"}, "final_stocks": []})
        self.assertIn("空仓观望", text)
        self.assertIn("不强行交易", text)


class RunScheduledTestCase(unittest.TestCase):
    @patch("src.services.sparrow_schedule._today_is_trading_day", return_value=False)
    def test_skips_on_non_trading_day(self, _mock_trading) -> None:
        result = run_sparrow_screen_scheduled(notify=True)
        self.assertEqual(result["status"], "skipped_not_trading_day")

    @patch("src.services.sparrow_schedule._send_notification", return_value=True)
    @patch(
        "src.services.sparrow_schedule._run_scheduled_once_async",
        return_value=_completed_payload(),
    )
    @patch("src.services.sparrow_schedule._today_is_trading_day", return_value=True)
    def test_completed_pushes_notification(self, _mock_trading, _mock_run, mock_send) -> None:
        result = run_sparrow_screen_scheduled(notify=True)
        mock_send.assert_called_once()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["final_stock_count"], 1)

    @patch("src.services.sparrow_schedule._send_notification")
    @patch(
        "src.services.sparrow_schedule._run_scheduled_once_async",
        return_value=_completed_payload(),
    )
    @patch("src.services.sparrow_schedule._today_is_trading_day", return_value=True)
    def test_notify_false_skips_push(self, _mock_trading, _mock_run, mock_send) -> None:
        result = run_sparrow_screen_scheduled(notify=False)
        mock_send.assert_not_called()
        self.assertEqual(result["status"], "completed")

    @patch("src.services.sparrow_schedule._today_is_trading_day", return_value=True)
    @patch(
        "src.services.sparrow_schedule._run_scheduled_once_async",
        side_effect=RuntimeError("boom"),
    )
    def test_failure_is_captured(self, _mock_run, _mock_trading) -> None:
        result = run_sparrow_screen_scheduled(notify=True)
        self.assertEqual(result["status"], "failed")
        self.assertIn("boom", result["error"])


class SchedulerAdditionalTaskTestCase(unittest.TestCase):
    def test_additional_daily_task_registered_at_time(self) -> None:
        from src.scheduler import Scheduler

        scheduler = Scheduler(schedule_time="18:00", register_signals=False)
        try:
            calls = []

            def sample_task() -> None:
                calls.append(datetime.now())

            jobs = scheduler.add_additional_daily_task(sample_task, times="14:45", name="sparrow")
            self.assertEqual(len(jobs), 1)
            registered = [j for j in scheduler.schedule.get_jobs() if j is not None]
            self.assertTrue(any(j.next_run.strftime("%H:%M") == "14:45" for j in registered))
        finally:
            scheduler.stop()

    def test_runtime_scheduler_sparrow_times(self) -> None:
        from src.config import Config
        from src.services.runtime_scheduler import RuntimeSchedulerService

        service = RuntimeSchedulerService(owns_schedule=False)
        disabled = Config()
        disabled.sparrow_auto_screen_enabled = False
        self.assertEqual(service._current_sparrow_times(disabled), [])

        enabled = Config()
        enabled.sparrow_auto_screen_enabled = True
        enabled.sparrow_auto_screen_time = "14:45"
        self.assertEqual(service._current_sparrow_times(enabled), ["14:45"])


if __name__ == "__main__":
    unittest.main()
