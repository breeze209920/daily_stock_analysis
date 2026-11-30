# -*- coding: utf-8 -*-
"""审计 M9：main → api 同进程调度交接（RuntimeSchedulerHandoff）单元测试。"""

import threading
import unittest

from src.services.runtime_scheduler import (
    RuntimeSchedulerHandoff,
    pop_runtime_scheduler_handoff,
    set_runtime_scheduler_handoff,
)


class TestRuntimeSchedulerHandoff(unittest.TestCase):
    def tearDown(self):
        pop_runtime_scheduler_handoff()

    def test_set_then_pop(self):
        handoff = RuntimeSchedulerHandoff(
            suppress_start=True,
            force_enabled=False,
            run_immediately=True,
            args={"dry_run": True, "workers": 4},
        )
        set_runtime_scheduler_handoff(handoff)
        popped = pop_runtime_scheduler_handoff()
        self.assertIsNotNone(popped)
        self.assertTrue(popped.suppress_start)
        self.assertFalse(popped.force_enabled)
        self.assertTrue(popped.run_immediately)
        self.assertEqual(popped.args, {"dry_run": True, "workers": 4})

    def test_pop_clears_state(self):
        set_runtime_scheduler_handoff(RuntimeSchedulerHandoff())
        self.assertIsNotNone(pop_runtime_scheduler_handoff())
        self.assertIsNone(pop_runtime_scheduler_handoff())

    def test_empty_pop(self):
        self.assertIsNone(pop_runtime_scheduler_handoff())

    def test_defaults_args_empty_dict(self):
        handoff = RuntimeSchedulerHandoff()
        self.assertEqual(handoff.args, {})
        self.assertIsNone(handoff.run_immediately)
        self.assertFalse(handoff.suppress_start)
        self.assertFalse(handoff.force_enabled)

    def test_last_write_wins(self):
        first = RuntimeSchedulerHandoff(suppress_start=True)
        second = RuntimeSchedulerHandoff(suppress_start=False)
        set_runtime_scheduler_handoff(first)
        set_runtime_scheduler_handoff(second)
        popped = pop_runtime_scheduler_handoff()
        self.assertFalse(popped.suppress_start)


class TestHandoffThreadSafety(unittest.TestCase):
    def test_concurrent_set_pop(self):
        errors = []

        def writer():
            for _ in range(50):
                set_runtime_scheduler_handoff(RuntimeSchedulerHandoff())

        def reader():
            for _ in range(50):
                result = pop_runtime_scheduler_handoff()
                if result is not None and result.args is None:
                    errors.append("args must not be None")

        threads = [threading.Thread(target=writer), threading.Thread(target=reader)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        # 最终状态确定：要么空，要么有完整 handoff
        leftover = pop_runtime_scheduler_handoff()
        self.assertTrue(leftover is None or isinstance(leftover, RuntimeSchedulerHandoff))


if __name__ == "__main__":
    unittest.main()
