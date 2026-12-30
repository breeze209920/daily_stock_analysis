# -*- coding: utf-8 -*-
"""开盘前市场分析 API。

- GET  /pre-market/latest  最近一次开盘前分析（默认取最近 1 条）
- GET  /pre-market/history 历史分析列表
- POST /pre-market/run     手动触发/强制刷新当日分析
"""

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from src.services.pre_market_service import PreMarketAnalysisService

router = APIRouter()


def get_pre_market_service() -> PreMarketAnalysisService:
    return PreMarketAnalysisService()


class RunPreMarketRequest(BaseModel):
    record_date: Optional[date] = None
    force: bool = False


@router.get("/latest")
async def get_latest_pre_market(
    service: PreMarketAnalysisService = Depends(get_pre_market_service),
):
    return await run_in_threadpool(_get_latest_pre_market_sync, service)


def _get_latest_pre_market_sync(service: PreMarketAnalysisService):
    rows = service.get_latest(limit=1)
    if not rows:
        return {"success": True, "data": None, "message": "今日尚无开盘前分析，可在交易时段手动触发"}
    return {"success": True, "data": rows[0]}


@router.get("/history")
async def get_pre_market_history(
    limit: int = 7,
    service: PreMarketAnalysisService = Depends(get_pre_market_service),
):
    return await run_in_threadpool(_get_pre_market_history_sync, limit, service)


def _get_pre_market_history_sync(limit: int, service: PreMarketAnalysisService):
    limit = max(1, min(int(limit), 30))
    return {"success": True, "data": service.get_latest(limit=limit)}


@router.post("/run")
async def run_pre_market(
    req: RunPreMarketRequest,
    service: PreMarketAnalysisService = Depends(get_pre_market_service),
):
    try:
        import asyncio

        result = await asyncio.to_thread(
            service.run_analysis,
            record_date=req.record_date,
            force=req.force,
        )
        return {"success": True, "data": result}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc))
