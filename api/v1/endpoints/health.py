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
from starlette.concurrency import run_in_threadpool

from api.v1.schemas.common import HealthResponse

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get(
    "/health",
    response_model=HealthResponse,
    tags=["Health"],
    summary="健康检查（API v1 标准入口）",
    description="进程存活探针，与 /health 等价；仅为 API v1 命名空间下的标准入口。",
)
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
        # COUNT 是同步 SQLite 读，放线程池，避免探测接口自己卡事件循环。
        "shared_pool": await run_in_threadpool(_shared_pool_diagnostics),
        # P07：Kronos 标定过期会在服务内部整体失效并静默回落到中性倍数，
        # 过去没有任何可观测出口。这里只读地暴露两端标定的新鲜度，运维盯着
        # /health/dependencies 即可发现「标定已停更」，而不用等预测精度悄悄退化。
        "kronos_calibration": await run_in_threadpool(_kronos_calibration_diagnostics),
    }


def _kronos_calibration_diagnostics() -> dict:
    """Kronos 带宽 / horizon 标定新鲜度（只读、廉价、失败不影响健康结论）。

    horizon 模块在过期时会把整个 payload 置空（describe 的 generated_at 也随之变 None），
    因此这里直接读盘上 meta.generated_at 判断真实停更时间，而不是只看运行时加载结果。
    """
    import json
    from pathlib import Path

    out: dict = {}
    for name, module_path, rel_path in (
        ("band", "src.services.kronos.band_calibration", "data/kronos_band_calibration.json"),
        ("horizon", "src.services.kronos.horizon_calibration", "data/kronos_horizon_calibration.json"),
    ):
        try:
            import importlib
            from datetime import datetime, timezone

            describe = importlib.import_module(module_path).describe
            info = describe() or {}
            # 盘上原始生成时间（过期后 horizon 的 describe 会丢，这里兜住）
            raw_generated = info.get("generated_at")
            if raw_generated is None:
                path = Path(rel_path)
                if not path.is_absolute():
                    path = Path(__file__).resolve().parents[3] / path
                if path.exists():
                    with open(path, encoding="utf-8") as handle:
                        raw_generated = (json.load(handle).get("meta") or {}).get("generated_at")
            stale_days = 45
            stale = bool(info.get("stale"))
            if raw_generated and not stale:
                try:
                    text = str(raw_generated).replace("Z", "+00:00")
                    moment = datetime.fromisoformat(text)
                    if moment.tzinfo is None:
                        moment = moment.replace(tzinfo=timezone.utc)
                    stale = (datetime.now(timezone.utc) - moment).days > stale_days
                except ValueError:
                    pass
            out[name] = {
                "generated_at": raw_generated,
                "stale": stale,
                "loaded": bool(info.get("loaded", info.get("entries", 0))),
                "effective": stale is False and bool(info.get("loaded", info.get("entries", 0))),
            }
        except Exception as exc:  # noqa: BLE001 - 诊断失败不改变健康结论
            logger.debug("Kronos %s 标定诊断跳过: %s", name, exc)
            out[name] = {"error": str(exc)}
    out["stale_days"] = 45
    return out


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
