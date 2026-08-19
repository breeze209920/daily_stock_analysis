# -*- coding: utf-8 -*-
"""市场情绪分析（阶段五）。

把全市场涨跌统计（涨跌家数 / 涨停跌停）收敛为情绪分桶，供执行层联动入场门槛：
- 数据：DataFetcherManager.get_market_stats()（多源自动切换 + 按日 TTL 缓存）；
- 指标：advance_ratio = 上涨家数 / (上涨+下跌)，limit_up_ratio = 涨停占比；
- 分桶：panic / cautious / neutral / optimistic，映射入场分数增量（entry_extra）；
- 语义：市场普跌（<30% 上涨）时概率环境全面恶化，**禁止新开仓**（block=True，
  与 trend_down regime 同语义）；偏弱谨慎（30-42%）抬高入场门槛 +5；情绪乐观
  不奖励（防止追高情绪过热），仅回归基准门槛。
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

SENTIMENT_CACHE_TTL_SECONDS = 300.0

# 情绪分桶阈值（advance_ratio）与入场分数增量（entry_extra）
SENTIMENT_LEVELS = [
    ("panic", 0.0, 0.30, 0.0),       # block=True 由 classify 设置
    ("cautious", 0.30, 0.42, 5.0),
    ("neutral", 0.42, 0.60, 0.0),
    ("optimistic", 0.60, 1.01, 0.0),
]
SENTIMENT_LABELS = {
    "panic": "恐慌普跌", "cautious": "偏弱谨慎", "neutral": "中性", "optimistic": "情绪乐观",
}

_cache: Dict[str, Any] = {}


class MarketSentimentService:
    def __init__(self, ttl_seconds: float = SENTIMENT_CACHE_TTL_SECONDS) -> None:
        self.ttl_seconds = ttl_seconds

    @staticmethod
    def classify(stats: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """纯函数：市场统计 → 情绪分桶。stats 缺失/异常 → neutral（不干预执行）。"""
        if not stats:
            return {"level": "neutral", "label": "中性", "entry_extra": 0.0, "block": False,
                    "advance_ratio": None, "limit_up_ratio": None, "fallback": True}
        try:
            up = float(stats.get("up_count") or 0)
            down = float(stats.get("down_count") or 0)
            total = up + down
            if total <= 0:
                return {"level": "neutral", "label": "中性", "entry_extra": 0.0,
                        "advance_ratio": None, "limit_up_ratio": None, "fallback": True}
            advance = up / total
            limit_up = float(stats.get("limit_up_count") or 0)
            limit_down = float(stats.get("limit_down_count") or 0)
            limit_ratio = limit_up / max(1.0, limit_up + limit_down)
        except (TypeError, ValueError) as exc:  # noqa: BLE001
            logger.warning("[MarketSentiment] 情绪统计解析失败: %s", exc)
            return {"level": "neutral", "label": "中性", "entry_extra": 0.0, "block": False,
                    "advance_ratio": None, "limit_up_ratio": None, "fallback": True}
        for name, lo, hi, extra in SENTIMENT_LEVELS:
            if lo <= advance < hi:
                return {
                    "level": name,
                    "label": SENTIMENT_LABELS[name],
                    "entry_extra": extra,
                    "block": name == "panic",
                    "advance_ratio": round(advance, 4),
                    "limit_up_ratio": round(limit_ratio, 4),
                    "stats_source": stats.get("stats_source", "live"),
                    "fallback": False,
                }
        return {"level": "neutral", "label": "中性", "entry_extra": 0.0,
                "block": False,
                "advance_ratio": round(advance, 4),
                "limit_up_ratio": round(limit_ratio, 4),
                "stats_source": stats.get("stats_source", "live"), "fallback": False}

    def get_sentiment(self) -> Dict[str, Any]:
        """实时情绪（模块级 TTL 缓存，失败 fail-open 返回中性不干预）。"""
        now = time.monotonic()
        cached = _cache.get("payload")
        if cached and now - _cache.get("at", 0) < self.ttl_seconds:
            return cached
        try:
            from data_provider.base import DataFetcherManager

            stats = DataFetcherManager().get_market_stats(purpose="intraday_exec")
            result = self.classify(stats)
            _cache.update({"payload": result, "at": now})
            return result
        except Exception as exc:  # noqa: BLE001 - fail-open
            logger.warning("[MarketSentiment] 市场情绪获取失败: %s", exc)
            return self.classify(None)
