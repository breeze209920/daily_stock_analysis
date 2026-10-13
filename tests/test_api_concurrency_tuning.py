# -*- coding: utf-8 -*-
"""API 启动时的并发调优：默认执行器线程数与 anyio 线程池下限。"""

import asyncio
import os
import unittest
from unittest import mock

import anyio

from api.app import _tune_concurrency_limits


class ApiConcurrencyTuningTests(unittest.TestCase):
    def _tune_and_capture(self, env_value: str) -> dict:
        captured: dict = {}

        async def _run() -> None:
            with mock.patch.dict(os.environ, {"API_EXECUTOR_MAX_WORKERS": env_value}):
                _tune_concurrency_limits()
            loop = asyncio.get_running_loop()
            executor = getattr(loop, "_default_executor", None)
            captured["workers"] = getattr(executor, "_max_workers", None)
            captured["limiter"] = anyio.to_thread.current_default_thread_limiter().total_tokens

        asyncio.run(_run())
        return captured

    def test_executor_workers_follow_env(self) -> None:
        captured = self._tune_and_capture("64")
        self.assertEqual(captured["workers"], 64)

    def test_executor_workers_have_a_floor(self) -> None:
        # 明显的坏值不应把线程池缩到 1，避免现场调参把站点再次拖死。
        captured = self._tune_and_capture("1")
        self.assertIsNotNone(captured["workers"])
        self.assertGreaterEqual(captured["workers"], 8)

    def test_thread_limiter_floor_is_kept(self) -> None:
        captured = self._tune_and_capture("96")
        self.assertGreaterEqual(captured["limiter"], 24)


if __name__ == "__main__":
    unittest.main()
