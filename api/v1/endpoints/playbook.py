# -*- coding: utf-8 -*-
"""
================================================================================
开盘操盘作战指引 API (Pre-Market Playbook Endpoints)
================================================================================
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from src.services.pre_market_playbook_service import PreMarketPlaybookService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/playbook", tags=["操盘作战指引 (Playbook)"])
_service = PreMarketPlaybookService()


class PlaybookRunRequest(BaseModel):
    phase: Optional[str] = "all"  # pre_market / call_auction / open_momentum / intraday_defense / all
    date: Optional[str] = None
    send_notification: Optional[bool] = False


@router.get("/today", summary="获取今日最新的操盘作战指引")
async def get_today_playbook() -> Dict[str, Any]:
    """获取今日最新的开盘作战指引与各阶段实时评估"""
    try:
        data = _service.get_latest_playbook()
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
        items = _service.get_playbook_history(limit=limit)
        return {"code": 200, "message": "success", "data": items}
    except Exception as e:
        logger.error(f"[API] 获取历史作战指引失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/date/{target_date}", summary="按日期获取操盘作战指引")
async def get_playbook_by_date(target_date: str) -> Dict[str, Any]:
    """按 YYYY-MM-DD 日期获取对应的作战指引"""
    try:
        data = _service.get_playbook_by_date(target_date)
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
    """获取当前市场时钟、A50期指、北向意向与防守状态"""
    try:
        today_data = _service.get_latest_playbook()
        eval_auction = _service.evaluate_call_auction_authenticity()
        eval_momentum = _service.evaluate_opening_momentum()
        eval_defense = _service.monitor_intraday_defense()

        return {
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
