# -*- coding: utf-8 -*-
"""大盘情绪分进程级缓存（stale-while-revalidate，唯一实现）。

背景（性能复查 2026-12-19）：
    大盘情绪分每个交易日只由大盘复盘任务写入一次，但被两类高频路径读取：
      - ``KLinePredictor.evaluate_signal`` / ``project_paths``（逐标的各调一次）
      - ``TrendForecastService`` 的批量 3 日预测（旧实现名带 cached 却零缓存，
        每只股票都同步查一次库）

    旧实现有两个真实热点（逐阶段计时实测）：
      1. 首次冷启动 ~911ms（TTL 起始为 0，第一次必同步查库）；
      2. 每 60s TTL 过期后同步重查 ~74ms（生产真实 DB 更慢），批量分析时
         周期性拖慢整批。

统一为 **stale-while-revalidate**（与仓库 ``sim_trading/universe.py``、
``jiayi_composite_score.py`` 已验证的模式一致）：
    - 缓存新鲜：直接返回（微秒级）；
    - 缓存过期：后台单飞刷新，本次仍返回旧值，调用方永不等待查库；
    - 首次未加载：同样后台刷新，本次返回 None（情绪分是调节项，缺失即不折减，
      属代码既有安全降级路径），避免首波并发被 911ms 冷启动阻塞。

写入侧通过 :func:`invalidate_market_sentiment_cache` 主动失效，令复盘写入的
新分值在下一次读取即时生效，无需等待 TTL。generation 计数防止刷新在途时
的失效被旧值回写覆盖。
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Optional

logger = logging.getLogger(__name__)

_CACHE_TTL_SECONDS = 60.0

_value: Optional[float] = None
_loaded_at: float = 0.0
_refreshing: bool = False
_generation: int = 0
_db = None

_lock = threading.Lock()


def _load() -> Optional[float]:
    """同步查库取最新情绪分（仅后台刷新线程调用，绝不占调用方路径）。"""
    global _db
    try:
        from src.services.stock_value_service import StockValueService
        from src.storage import get_db

        if _db is None:
            # 缓存 DatabaseManager，避免 cwd 漂移后重新解析路径导致
            # 在临时目录创建并锁定 stock_analysis.db（WinError 32）。
            _db = get_db()
        return StockValueService.get_latest_market_sentiment(db=_db)
    except Exception as exc:  # noqa: BLE001 - 情绪读取失败不阻断引擎
        logger.debug("[MarketSentimentCache] 大盘情绪读取失败: %s", exc)
        return None


def _do_refresh(generation: int) -> None:
    """后台刷新：查库并更新缓存，finally 释放单飞标志。"""
    global _value, _loaded_at, _refreshing
    try:
        fresh = _load()
        with _lock:
            # generation 变化说明刷新期间发生了写入失效，旧值不得回写覆盖。
            if generation == _generation:
                _value = fresh
                _loaded_at = time.monotonic()
    finally:
        with _lock:
            _refreshing = False


def get_market_sentiment() -> Optional[float]:
    """读取大盘情绪分；永不因查库阻塞调用方。

    返回当前缓存值（首次未加载时为 None），并在过期/未加载时触发后台单飞刷新。
    """
    global _refreshing
    now = time.monotonic()
    with _lock:
        value = _value
        fresh = _loaded_at > 0 and (now - _loaded_at) <= _CACHE_TTL_SECONDS
        if fresh or _refreshing:
            return value
        _refreshing = True
        generation = _generation

    threading.Thread(
        target=_do_refresh,
        args=(generation,),
        daemon=True,
        name="market-sentiment-refresh",
    ).start()
    return value


def invalidate_market_sentiment_cache() -> None:
    """事件驱动失效：大盘复盘写入新情绪分后调用。

    递增 generation 使刷新在途的旧值不会回写覆盖；下一次读取会触发后台刷新
    拿到新值。不清空 ``_value``，让过期窗口内仍返回上一次的旧值（SWR 语义）。
    """
    global _loaded_at, _generation
    with _lock:
        _loaded_at = 0.0
        _generation += 1


def warm_market_sentiment_cache() -> Optional[float]:
    """同步预热缓存（供启动/基准预热入口显式调用）；返回加载到的值。"""
    global _value, _loaded_at, _refreshing, _generation
    fresh = _load()
    with _lock:
        _value = fresh
        _loaded_at = time.monotonic()
        _generation += 1
        _refreshing = False
    return fresh
