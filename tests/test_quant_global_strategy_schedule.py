# -*- coding: utf-8 -*-
"""P5 生产调度接入测试：默认关闭、固定预览、异常不外抛。"""

from __future__ import annotations

import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.services.quant.global_strategy_runtime import StrategyRuntime
from src.services.quant.global_strategy_schedule import (
    GlobalStrategyScheduleTask,
    build_global_strategy_background_tasks,
    default_input_provider,
    get_schedule_task,
    interval_seconds,
    reset_schedule_task,
)
from src.services.runtime_scheduler import RuntimeSchedulerService


def _config(**overrides: object) -> SimpleNamespace:
    base = {
        "global_strategy_schedule_enabled": False,
        "global_strategy_schedule_interval_minutes": 30,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _runtime() -> StrategyRuntime:
    return StrategyRuntime(data_dir=tempfile.mkdtemp(), clock=lambda: 1000.0)


class ScheduleTestCase(unittest.TestCase):
    def tearDown(self) -> None:
        reset_schedule_task()

    def test_disabled_by_default(self) -> None:
        self.assertEqual(build_global_strategy_background_tasks(_config()), [])

    def test_enabled_task_is_preview_only(self) -> None:
        cfg = _config(global_strategy_schedule_enabled=True,
                      global_strategy_schedule_interval_minutes=15)
        tasks = build_global_strategy_background_tasks(cfg)
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["name"], "global_strategy")
        self.assertEqual(tasks[0]["interval_seconds"], 900)
        self.assertFalse(tasks[0]["run_immediately"])

    def test_interval_parsing_is_bounded(self) -> None:
        self.assertEqual(interval_seconds(_config()), 1800)
        self.assertEqual(interval_seconds(_config(global_strategy_schedule_interval_minutes="bad")), 1800)
        self.assertEqual(interval_seconds(_config(global_strategy_schedule_interval_minutes=0)), 60)
        self.assertEqual(interval_seconds(_config(global_strategy_schedule_interval_minutes=99999)), 86400)

    def test_default_provider_reads_high_accuracy_rows_only(self) -> None:
        with patch(
            "src.services.ledger_four_price_rank.export_rows",
            return_value={"target_date": "2026-12-14", "rows": [{"stock_code": "600000"}]},
        ) as export:
            payload = default_input_provider()
        export.assert_called_once_with(tier="strict", accuracy="high", basis="composite")
        self.assertEqual(payload["positions"], [])
        self.assertEqual(payload["target_date"], "2026-12-14")
        self.assertEqual(len(payload["four_price_rows"]), 1)

    def test_run_once_uses_dry_run_and_never_authorizes(self) -> None:
        rt = _runtime()
        task = GlobalStrategyScheduleTask(
            runtime=rt,
            input_provider=lambda: {
                "four_price_rows": [{
                    "stock_code": "600000", "prob_up": 70, "expected_pct": 2.0,
                }],
                "positions": [],
            },
        )
        summary = task.run_once()
        self.assertEqual(summary["status"], "ok")
        self.assertFalse(summary["dispatch_executed"])
        cycles = rt.list_cycles()
        self.assertEqual(len(cycles), 1)
        self.assertFalse(cycles[0]["dispatch_requested"])
        self.assertEqual(task.last_result["cycle_id"], cycles[0]["cycle_id"])

    def test_run_once_swallows_provider_failure(self) -> None:
        def broken() -> None:
            raise RuntimeError("data source down")

        task = GlobalStrategyScheduleTask(runtime=_runtime(), input_provider=broken)
        summary = task.run_once()  # 不得抛出
        self.assertEqual(summary["status"], "error")
        self.assertIn("data source down", summary["error"])
        self.assertEqual(task.last_result["status"], "error")

    def test_singleton_and_injection(self) -> None:
        self.assertIs(get_schedule_task(), get_schedule_task())
        custom = GlobalStrategyScheduleTask(runtime=_runtime())
        reset_schedule_task(custom)
        self.assertIs(get_schedule_task(), custom)

    def test_runtime_scheduler_wires_task_when_enabled(self) -> None:
        service = RuntimeSchedulerService(
            config_provider=lambda: _config(),
        )
        self.assertEqual(
            service._current_global_strategy_background_tasks(_config()), []
        )
        enabled = _config(global_strategy_schedule_enabled=True)
        tasks = service._current_global_strategy_background_tasks(enabled)
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["name"], "global_strategy")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
