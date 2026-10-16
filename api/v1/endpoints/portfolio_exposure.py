# -*- coding: utf-8 -*-
import asyncio
import threading
import time
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query

from src.services.portfolio_exposure_service import PortfolioExposureService

router = APIRouter()

# 敞口同样变化很慢（按日/按仓），进程内 60 秒缓存够用；关键是别再同步跑在事件循环里
_EXPOSURE_TTL_SECONDS = 60.0
_exposure_lock = threading.Lock()
_exposure_cache: Dict[str, Any] = {}

@router.get("/exposure")
async def get_portfolio_exposure(
    priority_filter: Optional[str] = Query(None, description="过滤标识，比如 SHADOW 或 N1")
) -> Dict[str, Any]:
    """
    获取投资组合风险敞口（行业集中度、市值分布等）。
    """
    try:
        svc = PortfolioExposureService()
        # 2026-10-16：该计算为同步重活（实测单次 >20 秒），直接跑在 async def 里会把
        # FastAPI 单事件循环占住，导致同期所有接口（含 /api/health）排队 —— 改为线程池 +
        # 60 秒进程内缓存（键含 priority_filter）。
        key = priority_filter or ""
        now = time.time()
        with _exposure_lock:
            cached = _exposure_cache.get(key)
        if cached is not None and (now - cached[0]) < _EXPOSURE_TTL_SECONDS:
            return cached[1]
        payload = await asyncio.to_thread(svc.calculate_exposure, priority_filter)
        with _exposure_lock:
            _exposure_cache[key] = (time.time(), payload)
        return payload
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
