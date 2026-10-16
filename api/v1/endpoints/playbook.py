# -*- coding: utf-8 -*-
"""
================================================================================
开盘操盘作战指引 API (Pre-Market Playbook Endpoints)
================================================================================
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from src.services.pre_market_playbook_service import PreMarketPlaybookService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/playbook", tags=["操盘作战指引 (Playbook)"])
_service = PreMarketPlaybookService()

# `/status` 的进程内短缓存（见 get_playbook_status 的说明：面板按分钟级刷新）
_STATUS_TTL_SECONDS = 30.0
_STATUS_LOCK = threading.Lock()
_STATUS_CACHE: Dict[str, Any] = {"at": 0.0, "data": None}


class PlaybookRunRequest(BaseModel):
    phase: Optional[str] = "all"  # pre_market / call_auction / open_momentum / intraday_defense / all
    date: Optional[str] = None
    send_notification: Optional[bool] = False


@router.get("/today", summary="获取今日最新的操盘作战指引")
async def get_today_playbook() -> Dict[str, Any]:
    """获取今日最新的开盘作战指引与各阶段实时评估。

    2026-10-16：同步服务调用改走线程池 —— 本接口冷启动实测 25 秒级，
    直接跑在 ``async def`` 里会顺带把整站请求一起拖住。
    """
    try:
        data = await asyncio.to_thread(_service.get_latest_playbook)
        return {"code": 200, "message": "success", "data": data}
    except Exception as e:
        logger.error(f"[API] 获取今日作战指引失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/history", summary="获取历史操盘作战指引记录")
async def get_playbook_history(
    limit: int = Query(default=15, ge=1, le=60, description="历史记录条数")
) -> Dict[str, Any]:
    """获取历史作战指引列表与复盘概要"""
    try:
        items = await asyncio.to_thread(_service.get_playbook_history, limit=limit)
        return {"code": 200, "message": "success", "data": items}
    except Exception as e:
        logger.error(f"[API] 获取历史作战指引失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/date/{target_date}", summary="按日期获取操盘作战指引")
async def get_playbook_by_date(target_date: str) -> Dict[str, Any]:
    """按 YYYY-MM-DD 日期获取对应的作战指引"""
    try:
        data = await asyncio.to_thread(_service.get_playbook_by_date, target_date)
        if not data:
            raise HTTPException(status_code=404, detail=f"未找到 {target_date} 的作战指引记录")
        return {"code": 200, "message": "success", "data": data}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[API] 查询指引失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/status", summary="获取当前市场时段状态与实时作战指标")
async def get_playbook_status() -> Dict[str, Any]:
    """获取当前市场时钟、A50期指、北向意向与防守状态。

    2026-10-16 性能修复（服务器实测 12.2–36.5 秒/次）：
      1) 这 4 个评估都是**同步**服务调用，此前直接跑在 ``async def`` 里 —— 单个请求就把
         FastAPI 的单事件循环占住十几秒，期间 /api/health 等所有接口一起排队
         （整站"偶发卡顿"的根因之一）。现在整体丢进线程池（``asyncio.to_thread``）。
      2) 面板语义是分钟级刷新，加 30 秒进程内 TTL 缓存，避免前端轮询 / 多人同时打开
         反复重算；缓存只存"评估结果"，不改变任何计算口径。
    """
    now = time.time()
    with _STATUS_LOCK:
        cached = _STATUS_CACHE["data"]
        fresh = cached is not None and (now - float(_STATUS_CACHE["at"])) < _STATUS_TTL_SECONDS
    if fresh:
        return cached

    try:
        def _collect() -> Dict[str, Any]:
            """同步收集（在线程里跑，避免阻塞事件循环）。"""
            return {
                "today_data": _service.get_latest_playbook(),
                "eval_auction": _service.evaluate_call_auction_authenticity(),
                "eval_momentum": _service.evaluate_opening_momentum(),
                "eval_defense": _service.monitor_intraday_defense(),
            }

        parts = await asyncio.to_thread(_collect)
        today_data = parts["today_data"]
        eval_auction = parts["eval_auction"]
        eval_momentum = parts["eval_momentum"]
        eval_defense = parts["eval_defense"]

        payload = {
            "code": 200,
            "message": "success",
            "data": {
                "market_tone": today_data.get("market_tone"),
                "tone_label": today_data.get("tone_label"),
                "suggested_position": today_data.get("suggested_position"),
                "min_cash_ratio": 30,
                "a50_quote": today_data.get("a50_quote"),
                "call_auction": eval_auction,
                "opening_momentum": eval_momentum,
                "intraday_defense": eval_defense,
            },
        }
        with _STATUS_LOCK:
            _STATUS_CACHE["at"] = time.time()
            _STATUS_CACHE["data"] = payload
        return payload
    except Exception as e:
        logger.error(f"[API] 获取作战状态概览失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/run", summary="手动执行/刷新指定时段作战指引")
async def run_playbook(req: PlaybookRunRequest) -> Dict[str, Any]:
    """手动执行或重跑作战指引生成"""
    try:
        phase = req.phase or "all"
        res: Dict[str, Any] = {}

        if phase in ("pre_market", "all"):
            res["pre_market"] = _service.generate_pre_market_playbook()
        if phase in ("call_auction", "all"):
            res["call_auction"] = _service.evaluate_call_auction_authenticity()
        if phase in ("open_momentum", "all"):
            res["open_momentum"] = _service.evaluate_opening_momentum()
        if phase in ("intraday_defense", "all"):
            res["intraday_defense"] = _service.monitor_intraday_defense()

        if req.send_notification and "pre_market" in res:
            _service.push_playbook_notification(res["pre_market"])

        return {"code": 200, "message": "执行成功", "data": res}
    except Exception as e:
        logger.error(f"[API] 执行作战指引分析失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
