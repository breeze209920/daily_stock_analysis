# -*- coding: utf-8 -*-
"""
单元测试：纯本地量化智能研报生成器 (Local Narrative Generator)
"""

import unittest

from src.reports.local_narrative_generator import LocalNarrativeGenerator
from src.stock_analyzer import BuySignal, MACDStatus, TrendStatus, VolumeStatus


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
        self.ma20 = 55.8
        self.support_levels = [56.0, 54.5]
        self.resistance_levels = [62.0, 65.0]
        self.momentum_5 = 6.4
        self.momentum_20 = 11.2
        self.price_position_20 = 0.82
        self.rsi_12 = 67.3
        self.volume_ratio_5d = 1.38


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
        self.assertEqual(narrative["model_used"], "local_engine/v4.1_quant")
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

    def test_kronos_only_context_uses_real_levels_and_next_day_ohlc(self):
        trend_res = DummyTrendResult()
        quant_score = {
            "score": 63,
            "decision": "hold",
            "rationale": "技术面得分: 63; 基本面得分: 50",
        }
        kronos = {
            "success": True,
            "summary": {
                "next_day_open": 59.10,
                "next_day_high": 61.20,
                "next_day_low": 58.60,
                "next_day_close": 60.40,
                "next_day_change_pct": 3.25,
                "next_day_prob_up": 71.0,
                "next_day_confidence": 68.0,
            },
        }

        narrative = self.generator.generate_narrative(
            code="002836",
            name="新宏泽",
            trend_result=trend_res,
            kronos_prediction=kronos,
            quant_score=quant_score,
            realtime_quote={"price": 58.5, "change_pct": 1.84},
            language="zh",
        )

        summary = narrative["analysis_summary"]
        self.assertEqual(narrative["sentiment_score"], 63)
        self.assertIn("新宏泽(002836)", summary)
        self.assertIn("58.50", summary)
        self.assertIn("+1.84%", summary)
        self.assertIn("56.00", summary)
        self.assertIn("62.00", summary)
        self.assertIn("5日动量 +6.40%", summary)
        self.assertIn("Kronos次日预测", summary)
        self.assertIn("收60.40", summary)
        self.assertIn("+3.25%", summary)
        self.assertNotIn("MA20附近", summary)
        self.assertNotIn("近期前高", summary)


if __name__ == "__main__":
    unittest.main()
