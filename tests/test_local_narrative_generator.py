# -*- coding: utf-8 -*-
"""
单元测试：纯本地量化智能研报生成器 (Local Narrative Generator)
"""

import unittest
from src.reports.local_narrative_generator import LocalNarrativeGenerator
from src.stock_analyzer import TrendStatus, VolumeStatus, BuySignal, MACDStatus


class DummyTrendResult:
    def __init__(self):
        self.signal_score = 82
        self.trend_status = TrendStatus.STRONG_BULL
        self.volume_status = VolumeStatus.HEAVY_VOLUME_UP
        self.macd_status = MACDStatus.GOLDEN_CROSS_ZERO
        self.buy_signal = BuySignal.STRONG_BUY
        self.bias_ma5 = 2.3
        self.current_price = 58.5
        self.change_pct = 4.2


class TestLocalNarrativeGenerator(unittest.TestCase):
    def setUp(self):
        self.generator = LocalNarrativeGenerator(default_language="zh")

    def test_generate_narrative_with_full_context(self):
        trend_res = DummyTrendResult()
        kline_pred = {
            "score": 85,
            "action": "strong_buy",
            "confidence": 0.85,
            "support_levels": [56.0, 54.5],
            "resistance_levels": [62.0, 65.0],
            "projected_paths": {
                "base": {"target": "61.50"},
                "bull": {"target": "64.80"},
                "bear": {"target": "55.00"},
            },
        }
        realtime = {"price": 58.5, "change_pct": 4.2}

        narrative = self.generator.generate_narrative(
            code="600519",
            name="贵州茅台",
            trend_result=trend_res,
            kline_prediction=kline_pred,
            realtime_quote=realtime,
            language="zh",
        )

        self.assertTrue(narrative["success"])
        self.assertEqual(narrative["sentiment_score"], 85)
        self.assertEqual(narrative["action"], "strong_buy")
        self.assertEqual(narrative["decision_type"], "buy")
        self.assertIn("56.00", narrative["trend_analysis"])
        self.assertIn("62.00", narrative["trend_analysis"])
        self.assertIn("基准情景", narrative["short_term_outlook"])
        self.assertEqual(narrative["model_used"], "local_engine/v4.0_quant")
        self.assertIsNotNone(narrative["dashboard"])
        self.assertEqual(narrative["dashboard"]["version"], "4.0_local_engine")

    def test_generate_narrative_english(self):
        trend_res = DummyTrendResult()
        kline_pred = {
            "score": 78,
            "action": "buy",
            "confidence": 0.75,
            "support_levels": [100.0],
            "resistance_levels": [120.0],
        }

        narrative = self.generator.generate_narrative(
            code="AAPL",
            name="Apple Inc.",
            trend_result=trend_res,
            kline_prediction=kline_pred,
            language="en",
        )

        self.assertTrue(narrative["success"])
        self.assertIn("Apple Inc.", narrative["analysis_summary"])
        self.assertIn("Local Engine Rating", narrative["analysis_summary"])
        self.assertEqual(narrative["decision_type"], "buy")


if __name__ == "__main__":
    unittest.main()
