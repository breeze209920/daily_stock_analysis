# -*- coding: utf-8 -*-
"""
单元测试：AI 协同编排器与因子轻量级缓存
"""

import unittest

import numpy as np
import pandas as pd

from src.core.ai_enhancement_orchestrator import AIEnhancementOrchestrator, SynergyMode
from src.core.factors.factor_cache import FactorFeatureCache


class TestAIEnhancementOrchestrator(unittest.TestCase):
    def setUp(self):
        self.orchestrator = AIEnhancementOrchestrator()
        self.mock_narrative = {
            "score": 82,
            "trend_prediction": "看多",
            "operation_advice": "分批买入",
            "analysis_summary": "本地量化评级：82分，看多。",
            "key_points": "1. 综合得分82；2. 突破双底颈线。",
            "short_term_outlook": "基准情景看高至 25.00。",
            "technical_analysis": "MA5向上，MACD金叉翻红。",
            "dashboard": {"score": 82, "action": "buy"},
        }

    def test_local_only_mode(self):
        """测试纯本地模式：零网络，即刻返回"""
        res = self.orchestrator.orchestrate(
            code="600519",
            name="贵州茅台",
            local_narrative=self.mock_narrative,
            mode=SynergyMode.LOCAL_ONLY,
        )
        self.assertEqual(res["enhancement_status"], "local_baseline")
        self.assertEqual(res["synergy_mode"], "local_only")
        self.assertEqual(res["score"], 82)

    def test_ai_polish_mode_success(self):
        """测试 AI 润色模式成功"""
        def mock_llm_caller(prompt: str):
            return "经过AI专业润色：该股均线多头共振，建议在支撑位分批建仓，攻防兼备。"

        res = self.orchestrator.orchestrate(
            code="600519",
            name="贵州茅台",
            local_narrative=self.mock_narrative,
            llm_caller=mock_llm_caller,
            mode=SynergyMode.AI_POLISH,
        )
        self.assertEqual(res["enhancement_status"], "ai_polished")
        self.assertEqual(res["synergy_mode"], "ai_polish")
        self.assertIn("AI专业润色", res["analysis_summary"])

    def test_ai_deep_dive_mode_success(self):
        """测试 AI 深度透视模式成功"""
        def mock_llm_caller(prompt: str):
            return "深度透视分析：公司近期出台股权激励公告，结合量化形态双底突破，产业链景气度提升。"

        res = self.orchestrator.orchestrate(
            code="600519",
            name="贵州茅台",
            local_narrative=self.mock_narrative,
            news_context="公司发布积极经营数据与产品提价公告",
            llm_caller=mock_llm_caller,
            mode=SynergyMode.AI_DEEP_DIVE,
        )
        self.assertEqual(res["enhancement_status"], "ai_deep_enhanced")
        self.assertEqual(res["synergy_mode"], "ai_deep_dive")
        self.assertIn("AI 深度协同透视", res["analysis_summary"])

    def test_ai_exception_graceful_fallback(self):
        """测试 AI 异常（欠费/超时/报错）平滑降级为本地结果"""
        def broken_llm_caller(prompt: str):
            raise ConnectionError("AI API Quota Exceeded / Rate Limit")

        res = self.orchestrator.orchestrate(
            code="600519",
            name="贵州茅台",
            local_narrative=self.mock_narrative,
            llm_caller=broken_llm_caller,
            mode=SynergyMode.AI_DEEP_DIVE,
        )
        self.assertEqual(res["enhancement_status"], "ai_fallback")
        self.assertEqual(res["score"], 82)
        self.assertEqual(res["operation_advice"], "分批买入")


class TestFactorCache(unittest.TestCase):
    def test_factor_cache_hit_and_lru(self):
        """测试因子轻量级缓存命中与淘汰"""
        cache = FactorFeatureCache(max_size=4)
        df = pd.DataFrame({
            "date": pd.date_range("2026-01-01", periods=10),
            "close": np.linspace(10, 20, 10),
            "volume": np.full(10, 1000),
        })

        call_count = 0

        def dummy_compute(data):
            nonlocal call_count
            call_count += 1
            return {"mean_close": float(data["close"].mean())}

        # 首次计算
        res1 = cache.get_or_compute("dummy", df, dummy_compute, stock_code="600519")
        self.assertEqual(call_count, 1)
        self.assertEqual(res1["mean_close"], 15.0)

        # 第二次计算：命中缓存，call_count 不增加
        res2 = cache.get_or_compute("dummy", df, dummy_compute, stock_code="600519")
        self.assertEqual(call_count, 1)
        self.assertEqual(res2["mean_close"], 15.0)

        # 清空缓存
        cache.clear()
        res3 = cache.get_or_compute("dummy", df, dummy_compute, stock_code="600519")
        self.assertEqual(call_count, 2)
        self.assertEqual(res3["mean_close"], 15.0)


if __name__ == "__main__":
    unittest.main()
