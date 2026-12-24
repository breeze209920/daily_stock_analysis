# -*- coding: utf-8 -*-
"""盯盘大屏模块化 Agent API。

- ``GET  /monitor-agents/agents``                 10 个单元清单与启停状态
- ``POST /monitor-agents/agents/{key}/toggle``    独立启停（调试用，内存态）
- ``POST /monitor-agents/run/{code}``             执行完整链路（可选强制刷新）
- ``POST /monitor-agents/agents/{key}/run/{code}`` 独立运行单个单元（自动带上游依赖）
- ``GET  /monitor-agents/metrics``                调度指标、熔断状态与告警

运行类端点会触发真实计算与缓存写入，必须使用 POST（避免 GET 被预取/爬虫/跨站
图片标签误触发，也避免浏览器缓存把计算结果当成可缓存资源）。

所有接口沿用 ``{"success": true, "data": ...}`` 包装，和 dashboard 接口保持一致。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Body, HTTPException, Path, Query
from starlette.concurrency import run_in_threadpool

from src.services import monitor_agents

logger = logging.getLogger(__name__)
router = APIRouter()

_VALID_KEYS = set(monitor_agents.AGENT_RUN_ORDER)


def _ensure_enabled() -> None:
    if not monitor_agents.service.enabled():
        raise HTTPException(status_code=404, detail="模块化 Agent 已按配置停用（DSA_MONITOR_AGENTS_ENABLED=false）")


def _ensure_key(key: str) -> None:
    if key not in _VALID_KEYS:
        raise HTTPException(status_code=404, detail=f"未知 Agent 单元：{key}")


@router.get("/agents", summary="Agent 单元清单与启停状态")
def list_agents() -> dict:
    return {
        "success": True,
        "data": {
            "master_enabled": monitor_agents.service.enabled(),
            "agents": monitor_agents.service.descriptors(),
        },
    }


@router.post("/agents/{key}/toggle", summary="独立启停单个 Agent 单元")
def toggle_agent(
    key: str = Path(..., description="Agent key，如 market / ohlc / validator"),
    enabled: bool = Body(..., embed=True, description="true=启用，false=停用"),
) -> dict:
    _ensure_key(key)
    state = monitor_agents.service.toggle(key, enabled)
    return {"success": True, "data": {"key": key, "enabled": state}}


@router.get("/metrics", summary="调度指标、熔断状态与告警")
def list_metrics() -> dict:
    return {
        "success": True,
        "data": monitor_agents.service.metrics_snapshot(),
    }


@router.post("/run/{code}", summary="执行完整 Agent 链路并输出 OHLC 优化结果")
async def run_pipeline(
    code: str,
    refresh: bool = Query(False, description="忽略 45s 缓存，强制重算"),
) -> dict:
    _ensure_enabled()
    data = await run_in_threadpool(monitor_agents.service.run, code, refresh=refresh)
    return {"success": True, "data": data}


@router.post("/agents/{key}/run/{code}", summary="独立运行单个 Agent 单元（含上游依赖轨迹）")
async def run_single_agent(
    key: str,
    code: str,
    refresh: bool = Query(False, description="忽略缓存并重新执行上游依赖"),
) -> dict:
    _ensure_enabled()
    _ensure_key(key)
    try:
        data = await run_in_threadpool(monitor_agents.service.run_single, key, code, refresh=refresh)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"未知 Agent 单元：{exc}") from exc
    return {"success": True, "data": data}
