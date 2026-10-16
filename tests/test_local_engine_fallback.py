# -*- coding: utf-8 -*-
"""
单元测试：GeminiAnalyzer 纯本地模式与无缝降级到本地量化引擎
"""

import unittest
from unittest.mock import patch

from src.analyzer import GeminiAnalyzer
from src.config import Config


class TestLocalEngineFallback(unittest.TestCase):
    def setUp(self):
        self.context = {
            "code": "600519",
            "stock_name": "贵州茅台",
            "realtime": {"price": 1800.0, "change_pct": 1.5},
            "kline_prediction": {
                "score": 75,
                "action": "buy",
                "confidence": 0.8,
                "support_levels": [1780.0],
                "resistance_levels": [1850.0],
            },
        }

    def test_pure_local_engine_mode(self):
        """测试配置为 pure_local 模式时，直接产出本地研报且不调用 LLM。"""
        cfg = Config(engine_execution_mode="pure_local")
        analyzer = GeminiAnalyzer(config=cfg)

        with patch.object(analyzer, "_call_litellm") as mock_llm:
            result = analyzer.analyze(self.context)

            mock_llm.assert_not_called()
            self.assertTrue(result.success)
            self.assertEqual(result.model_used, "local_engine/v4.1_quant")
            self.assertEqual(result.sentiment_score, 75)
            self.assertIn("1780.00", result.trend_analysis)

    def test_no_api_key_local_engine_fallback(self):
        """测试在未配置 API Key 时，自动降级为本地量化引擎。"""
        cfg = Config(enable_local_engine_fallback=True)
        analyzer = GeminiAnalyzer(config=cfg)

        with patch.object(analyzer, "is_available", return_value=False):
            result = analyzer.analyze(self.context)

            self.assertTrue(result.success)
            self.assertEqual(result.model_used, "local_engine/v4.1_quant")
            self.assertIn("贵州茅台", result.analysis_summary)

    def test_llm_exception_local_engine_fallback(self):
        """测试当 LLM 调用抛出异常（欠费/断网/超时）时，平滑降级为本地量化引擎。"""
        cfg = Config(enable_local_engine_fallback=True)
        analyzer = GeminiAnalyzer(config=cfg)

        with patch.object(analyzer, "is_available", return_value=True), \
             patch.object(analyzer, "_call_litellm", side_effect=RuntimeError("LiteLLM RateLimit/QuotaExceeded")):
            result = analyzer.analyze(self.context)

            self.assertTrue(result.success)
            self.assertEqual(result.model_used, "local_engine/v4.1_quant")
            self.assertIn("本地量化引擎", result.analysis_summary)


if __name__ == "__main__":
    unittest.main()
