# -*- coding: utf-8 -*-
"""
集成测试：StockAnalyzer 双模式与 AI 协同增强全链路测试
"""

import unittest
from unittest.mock import MagicMock

import pandas as pd

from src.analyzer import GeminiAnalyzer
from src.config import Config


class TestAnalyzerSynergy(unittest.TestCase):
    def setUp(self):
        self.config = Config()
        self.analyzer = GeminiAnalyzer(config=self.config)
        self.mock_context = {
            "code": "600519",
            "stock_name": "贵州茅台",
            "daily_data": pd.DataFrame({"close": [100.0, 102.0], "volume": [1000, 1200]}),
            "realtime": {"current_price": 102.0, "change_pct": 2.0},
            "kline_prediction": {"score": 85, "action": "buy", "confidence": 0.8},
        }

    def test_pure_local_fastpath(self):
        """测试纯本地 FastPath 执行与交付"""
        self.config.engine_execution_mode = "pure_local"
        res = self.analyzer.analyze(self.mock_context)

        self.assertTrue(res.success)
        self.assertEqual(res.code, "600519")
        self.assertEqual(res.name, "贵州茅台")
        self.assertEqual(res.model_used, "local_engine/v4.1_quant")
        self.assertEqual(res.sentiment_score, 85)
        self.assertEqual(res.decision_type, "buy")

    def test_ai_polish_synergy(self):
        """测试 AI 润色协同模式"""
        self.analyzer.generate_text = MagicMock(
            return_value="【AI研报润色】：茅台量价齐升，右侧多头通道稳固，维持买入评级。"
        )
        res = self.analyzer._create_local_engine_analysis_result(
            context=self.mock_context,
            code="600519",
            name="贵州茅台",
            report_language="zh",
            synergy_mode="ai_polish",
        )

        self.assertTrue(res.success)
        self.assertIn("ai_polished", res.model_used)
        self.assertIn("AI研报润色", res.analysis_summary)
        self.assertEqual(res.sentiment_score, 85)

    def test_ai_deep_dive_synergy(self):
        """测试 AI 深度透视模式"""
        self.analyzer.generate_text = MagicMock(
            return_value="宏观消费复苏，白酒龙头确定性溢价显现，结合双底突破买点。"
        )
        res = self.analyzer._create_local_engine_analysis_result(
            context=self.mock_context,
            code="600519",
            name="贵州茅台",
            report_language="zh",
            synergy_mode="ai_deep_dive",
            news_context="白酒消费旺季将至",
        )

        self.assertTrue(res.success)
        self.assertIn("ai_deep_enhanced", res.model_used)
        self.assertIn("AI 深度协同透视", res.analysis_summary)
        self.assertEqual(res.sentiment_score, 85)

    def test_ai_exception_fallback(self):
        """测试 AI 异常时平滑降级为本地 baseline"""
        self.analyzer.generate_text = MagicMock(side_effect=RuntimeError("LLM API Quota Exceeded"))
        res = self.analyzer._create_local_engine_analysis_result(
            context=self.mock_context,
            code="600519",
            name="贵州茅台",
            report_language="zh",
            synergy_mode="ai_polish",
        )

        self.assertTrue(res.success)
        self.assertIn("ai_fallback", res.model_used)
        self.assertEqual(res.sentiment_score, 85)


if __name__ == "__main__":
    unittest.main()
