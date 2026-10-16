# -*- coding: utf-8 -*-
"""
===================================
健康检查接口
===================================

职责：
1. 提供 /api/v1/health 健康检查接口
2. 用于负载均衡器和监控系统
"""

import logging
from datetime import datetime

from fastapi import APIRouter, HTTPException

from api.v1.schemas.common import HealthResponse

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    """
    健康检查接口

    进程存活探针：只反映「进程是否响应」，恒定 200，不探测任何外部依赖，
    因此可以安全地用于负载均衡器与容器 liveness 探针。

    Returns:
        HealthResponse: 包含服务状态和时间戳
    """
    return HealthResponse(
        status="ok",
        timestamp=datetime.now().isoformat()
    )


@router.get("/health/dependencies")
async def health_dependencies() -> dict:
    """依赖级健康检查：逐个探测 Redis / Mongo / 数据源 / LLM / Milvus / 通知渠道。

    与 ``/health`` 的区别：本接口反映真实依赖状态，用于排障与监控，
    不应作为容器 liveness 探针。

    始终返回 200，由 ``status`` 与 ``unhealthy`` 表达结论：
    Milvus、通知渠道等属于可选依赖，未启用时不应让整个探针变成「服务不可用」。
    仅当探测过程本身失败时返回 503。
    """
    from src.agent_core.managers import health_check_all

    try:
        components = await health_check_all()
    except Exception as exc:  # noqa: BLE001 - 探测执行失败本身也要给出可读结论
        logger.warning("依赖健康检查执行失败: %s", exc)
        raise HTTPException(
            status_code=503,
            detail={
                "error": "dependency_health_unavailable",
                "message": f"依赖健康检查执行失败: {exc}",
            },
        ) from exc

    unhealthy = sorted(name for name, ok in components.items() if not ok)
    return {
        "status": "ok" if not unhealthy else "degraded",
        "timestamp": datetime.now().isoformat(),
        "components": components,
        "unhealthy": unhealthy,
        # 公共池「行情秒回」的现场：窗口 + 池容量 + 命中/未命中计数。
        # 为什么放在依赖探针里：用户反复问的就是「查看个股到底有没有读公共池」，
        # 这里给出可读数字（进程内计数、一次 COUNT，不碰外部依赖）。
        "shared_pool": _shared_pool_diagnostics(),
    }


def _shared_pool_diagnostics() -> dict:
    """公共池诊断块（只读、廉价、失败不影响探针结论）。"""
    try:
        from src.services import stock_pool

        return {
            "quote_fresh_seconds": stock_pool.DEFAULT_QUOTE_FRESH_SECONDS,
            "quote_fresh_seconds_closed": stock_pool.DEFAULT_QUOTE_FRESH_SECONDS_CLOSED,
            "pool_size": stock_pool.pool_size(),
            "quote_stats": stock_pool.pooled_quote_stats(),
            "note": "quote_stats: hit_fresh=盘中命中池子、hit_closed=收盘后命中；miss_* 为未命中原因",
        }
    except Exception as exc:  # noqa: BLE001 - 诊断失败不改变健康结论
        logger.debug("公共池诊断跳过: %s", exc)
        return {"error": str(exc)}
