# -*- coding: utf-8 -*-
"""市场情绪分析服务单元测试（阶段五）。"""

from __future__ import annotations

import time
import unittest
from unittest.mock import patch

from src.services.quant import market_sentiment
from src.services.quant.market_sentiment import MarketSentimentService


class MarketSentimentClassifyTestCase(unittest.TestCase):
    def test_panic_blocks_entry(self) -> None:
        res = MarketSentimentService.classify({
            "up_count": 800, "down_count": 3600,
            "limit_up_count": 15, "limit_down_count": 120})
        self.assertEqual(res["level"], "panic")
        self.assertTrue(res["block"])
        self.assertAlmostEqual(res["advance_ratio"], 0.1818, places=3)

    def test_cautious_raises_floor(self) -> None:
        res = MarketSentimentService.classify({
            "up_count": 1500, "down_count": 2900,
            "limit_up_count": 30, "limit_down_count": 40})
        self.assertEqual(res["level"], "cautious")
        self.assertFalse(res["block"])
        self.assertEqual(res["entry_extra"], 5.0)

    def test_neutral_no_intervention(self) -> None:
        res = MarketSentimentService.classify({
            "up_count": 2500, "down_count": 1900,
            "limit_up_count": 50, "limit_down_count": 15})
        self.assertEqual(res["level"], "neutral")
        self.assertEqual(res["entry_extra"], 0.0)
        self.assertFalse(res["block"])

    def test_optimistic_no_reward(self) -> None:
        """情绪乐观不降低门槛（防止追高过热）。"""
        res = MarketSentimentService.classify({
            "up_count": 3300, "down_count": 900,
            "limit_up_count": 80, "limit_down_count": 5})
        self.assertEqual(res["level"], "optimistic")
        self.assertEqual(res["entry_extra"], 0.0)

    def test_missing_stats_fallback_neutral(self) -> None:
        res = MarketSentimentService.classify(None)
        self.assertEqual(res["level"], "neutral")
        self.assertTrue(res["fallback"])
        self.assertFalse(res["block"])

    def test_zero_total_fallback(self) -> None:
        res = MarketSentimentService.classify({"up_count": 0, "down_count": 0})
        self.assertEqual(res["level"], "neutral")
        self.assertTrue(res["fallback"])

    def test_stats_source_passthrough(self) -> None:
        """统计来源（仓库对齐/实时）透传到情绪结果，供面板标注。"""
        res = MarketSentimentService.classify({
            "up_count": 2500, "down_count": 1900,
            "limit_up_count": 50, "limit_down_count": 15,
            "stats_source": "warehouse"})
        self.assertEqual(res["stats_source"], "warehouse")
        res_live = MarketSentimentService.classify({
            "up_count": 2500, "down_count": 1900,
            "limit_up_count": 50, "limit_down_count": 15})
        self.assertEqual(res_live["stats_source"], "live")

    def test_get_sentiment_timeout_fails_closed(self) -> None:
        service = MarketSentimentService(ttl_seconds=0)
        with (
            patch.object(market_sentiment, "_cache", {}),
            patch.object(market_sentiment, "_fetch_fail_until", 0.0),
            patch.object(
                service,
                "_fetch_live_stats",
                side_effect=lambda: (time.sleep(0.2) or {}),
            ),
        ):
            result = service.get_sentiment(timeout_seconds=0.01)

        self.assertEqual(result["level"], "unavailable")
        self.assertTrue(result["block"])
        self.assertEqual(result["fallback_reason"], "timeout")


if __name__ == "__main__":
    unittest.main()
