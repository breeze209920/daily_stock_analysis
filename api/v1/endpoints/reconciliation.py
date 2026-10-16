# -*- coding: utf-8 -*-
"""
实盘对账与一致性审计 API 端点
"""

import asyncio
import threading
import time
from typing import Any, Dict

from fastapi import APIRouter, Query

from src.services.live_market_audit_service import LiveMarketAuditService

router = APIRouter()
_audit_service = LiveMarketAuditService()

"""
对账报告缓存（2026-10-16）

背景：本端点此前**完全忽略** ``force_refresh``，每次调用都重跑一遍全量对账（实测
服务器本机 20.5 / 24.2 / 22.5 秒），而且是同步调用跑在 ``async def`` 里 ——
单个请求就会把 FastAPI 的单事件循环占住 20 秒以上，期间其它所有接口（含 /api/health）
一起排队，表现成"整站偶发卡顿"。这里两处一起修：
  1) 走线程池（``asyncio.to_thread``），不再阻塞事件循环；
  2) 加进程内 TTL 缓存，并**按参数语义**处理 ``force_refresh``：默认命中缓存，显式
     ``force_refresh=true`` 才重算（这正是该参数原本该有的行为）。
"""
_AUDIT_TTL_SECONDS = 300.0
_audit_lock = threading.Lock()
_audit_cache: Dict[str, Any] = {"at": 0.0, "report": None}


@router.get("/live-audit", summary="获取最新实盘与系统推演对账报告")
async def get_live_market_audit(force_refresh: bool = Query(False, description="是否强制重新运行对账比对")):
    """
    运行或获取最新实盘样本对账报告：
    - 验证买卖意图与价格预期方向一致性
    - 验证 MA60 均线硬约束
    - 验证逆势防御红利正期望
    - 验证放量大阴线一票否决
    """
    now = time.time()
    if not force_refresh:
        with _audit_lock:
            cached = _audit_cache["report"]
            fresh = cached is not None and (now - float(_audit_cache["at"])) < _AUDIT_TTL_SECONDS
        if fresh:
            return cached

    report = await asyncio.to_thread(_audit_service.run_reconciliation)
    with _audit_lock:
        _audit_cache["at"] = time.time()
        _audit_cache["report"] = report
    return report
