# -*- coding: utf-8 -*-
"""
统一清理整个系统的运行期缓存（天气 / 股票指数 / 远程指数失败状态等）。

供「清系统缓存」入口（设置页 / 首页大盘天气刷新）调用，保证调用后相关接口
下一次请求都会重新计算或拉取最新数据，而不是命中陈旧缓存。
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict

logger = logging.getLogger(__name__)


def clear_system_caches() -> Dict[str, Any]:
    """清空系统内各模块的内存缓存，返回本次清理到的缓存清单。

    全部为 best-effort：单个模块清理失败只记日志，不影响其余模块。
    """
    cleared: list[str] = []

    # 1. 大盘天气内存缓存（/api/v1/weather/current）
    try:
        from src.services.market_weather import clear_weather_cache

        clear_weather_cache()
        cleared.append("weather")
    except Exception as exc:  # noqa: BLE001 - cache clearing must stay best-effort
        logger.warning("[system-cache] weather cache clear failed: %s", exc)

    # 2. 股票代码索引内存缓存（自动补全）
    try:
        from src.data.stock_index_loader import clear_stock_index_cache

        clear_stock_index_cache()
        cleared.append("stock_index_loader")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[system-cache] stock index loader cache clear failed: %s", exc)

    # 3. 远程股票指数下载失败抑制状态（解除熔断，允许立即重试）
    try:
        from src.services import stock_index_remote_service

        stock_index_remote_service._reset_remote_failure_state()
        cleared.append("stock_index_remote")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[system-cache] stock index remote failure state reset failed: %s", exc)

    logger.info("[system-cache] cleared: %s", cleared)
    return {"cleared": cleared, "timestamp": time.time()}
