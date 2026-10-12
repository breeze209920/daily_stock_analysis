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
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from concurrent.futures import Future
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
_fetch_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="market-sentiment")
_fetch_fail_until = 0.0
#: 在飞的全市场统计任务（单飞：同一时刻只允许一个，避免慢源把线程池排队堆满）
_fetch_future: Optional[Future] = None


def _store_finished_stats(future: "Future") -> None:
    """后台采集完成后把结果写进缓存。

    关键点：读侧只有几秒预算，而全市场统计实测要 45~80 秒（东财直连被拒后走新浪兜底）。
    若超时就把结果丢掉，缓存永远填不上，情绪将一直处于「不可用」——2026-10-12 盘中
    自动操盘整段没有成交就是这么来的。所以这里让迟到的结果也落进缓存。
    """
    try:
        stats = future.result()
    except Exception:  # noqa: BLE001 - 采集失败由读侧的超时/冷却分支负责
        return
    try:
        payload = MarketSentimentService.classify(stats)
        payload["stale"] = False
        _cache.update({"payload": payload, "at": time.monotonic()})
    except Exception:  # noqa: BLE001 - 解析失败不影响读侧
        return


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

    def get_sentiment(self, *, timeout_seconds: float = 6.0) -> Dict[str, Any]:
        """实时情绪（模块级 TTL 缓存；采集超时仅在「有陈旧值」时才降级拦截）。

        读到新鲜缓存直接返回；否则确保后台在采（迟到的结果会写进缓存），
        本次只用几秒等一等：等到了就用实时值，等不到就退回上一份陈旧值，
        连陈旧值都没有时返回 ``unavailable`` 且 **block=False**——
        情绪数据缺失不该把整段行情的开仓权限一并封掉（真正的普跌仍由 panic 分桶拦截）。
        """
        global _fetch_fail_until, _fetch_future
        now = time.monotonic()
        cached = _cache.get("payload")
        if cached and now - _cache.get("at", 0) < self.ttl_seconds:
            return cached
        if now < _fetch_fail_until:
            return self._fallback_payload(cached, reason="cooldown")
        future = self._ensure_fetch_started()
        try:
            stats = future.result(timeout=max(0.05, float(timeout_seconds)))
            result = self.classify(stats)
            result["stale"] = False
            _cache.update({"payload": result, "at": now})
            return result
        except FutureTimeoutError:
            _fetch_fail_until = now + 300.0
            logger.warning(
                "[MarketSentiment] 全市场统计 %.0fs 内未返回（后台继续采集），"
                "本轮用上一份情绪值放行，不封锁开仓",
                float(timeout_seconds),
            )
            return self._fallback_payload(cached, reason="timeout")
        except Exception as exc:  # noqa: BLE001 - fail-open
            _fetch_fail_until = now + 60.0
            logger.warning("[MarketSentiment] 市场情绪获取失败: %s", exc)
            return self._fallback_payload(cached, reason="error")

    def _ensure_fetch_started(self) -> "Future":
        """确保有一个在飞的全市场统计任务，并保证它的结果会落进缓存（单飞、幂等）。"""
        global _fetch_future
        if _fetch_future is None or _fetch_future.done():
            _fetch_future = _fetch_executor.submit(self._fetch_live_stats)
            _fetch_future.add_done_callback(_store_finished_stats)
        return _fetch_future

    @staticmethod
    def _fetch_live_stats() -> Optional[Dict[str, Any]]:
        from data_provider.base import DataFetcherManager

        return DataFetcherManager().get_market_stats(purpose="intraday_exec")

    @staticmethod
    def _fallback_payload(
        cached: Optional[Dict[str, Any]],
        *,
        reason: str,
    ) -> Dict[str, Any]:
        if cached:
            payload = dict(cached)
            payload["stale"] = True
            payload["fallback_reason"] = reason
            return payload
        payload = MarketSentimentService.classify(None)
        payload.update(
            {
                "level": "unavailable",
                "label": "市场情绪数据不可用",
                # 取不到情绪数据 ≠ 市场恐慌：这里不再封锁开仓，只如实标注不可用。
                # （真的普跌会由 panic 分桶拦；大盘下行由 regime 门禁拦。）
                "block": False,
                "unavailable": True,
                "stale": True,
                "fallback_reason": reason,
            }
        )
        return payload
