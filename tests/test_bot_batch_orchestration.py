# -*- coding: utf-8 -*-
"""审计 M17：bot 批量分析接入统一编排器的接线测试。

行为语义（交易日门控/大盘复盘/通知合并）由 tests/test_main_schedule_mode.py
对 run_full_analysis 的编排行为测试覆盖；本文件只固化 bot 入口的接线：
参数面（force_run=False 等默认语义）、query_source="bot"、source_message 透传。
"""

import argparse
import unittest
from unittest.mock import MagicMock, patch

from tests.litellm_stub import ensure_litellm_stub

ensure_litellm_stub()

from bot.commands.batch import BatchCommand


class TestBotBatchOrchestration(unittest.TestCase):
    """bot /batch 命令必须经 analysis_orchestration.run_full_analysis 编排。"""

    def setUp(self) -> None:
        self.cmd = BatchCommand()
        self.message = MagicMock()

    def test_batch_routes_through_orchestration_with_bot_source(self) -> None:
        with patch(
            "src.core.analysis_orchestration.run_full_analysis"
        ) as run_mock, patch("src.config.get_config", return_value=MagicMock()):
            self.cmd._run_batch_analysis(["600519", "000001"], self.message)

        run_mock.assert_called_once()
        args = run_mock.call_args.args
        kwargs = run_mock.call_args.kwargs

        # args: (config, bot_args)；stock_codes 为关键字传参
        self.assertEqual(kwargs["stock_codes"], ["600519", "000001"])
        bot_args = args[1]
        self.assertIsInstance(bot_args, argparse.Namespace)
        # 审计 M17 核心语义：交易日门控生效（bot 不再绕过非交易日跳过）
        self.assertFalse(bot_args.force_run)
        self.assertFalse(bot_args.dry_run)
        self.assertFalse(bot_args.no_notify)
        self.assertFalse(bot_args.no_market_review)
        self.assertFalse(bot_args.single_notify)
        # workers=None 保持 pipeline 自身默认并发（与原 bot 行为一致）
        self.assertIsNone(bot_args.workers)

        self.assertEqual(kwargs["query_source"], "bot")
        self.assertIs(kwargs["source_message"], self.message)

    def test_batch_failure_is_logged_not_raised(self) -> None:
        with patch(
            "src.core.analysis_orchestration.run_full_analysis",
            side_effect=RuntimeError("boom"),
        ), patch("src.config.get_config", return_value=MagicMock()):
            # 后台线程入口：异常必须留痕降级，不得抛出
            self.cmd._run_batch_analysis(["600519"], self.message)


if __name__ == "__main__":
    unittest.main()
