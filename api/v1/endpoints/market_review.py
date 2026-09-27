# -*- coding: utf-8 -*-
"""开盘前综合研判（市场研判 + MARKET REVIEW + 大盘复盘 + 个股分析预测）API。

- GET  /market-review/latest  最近一次综合研判报告
- GET  /market-review/history 历史报告列表
- POST /market-review/run     手动触发/强制刷新当日综合研判
"""

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from src.services.market_review_service import MarketReviewAsOfError, MarketReviewService

router = APIRouter()


def get_market_review_service() -> MarketReviewService:
    return MarketReviewService()


class RunMarketReviewRequest(BaseModel):
    record_date: Optional[date] = None
    force: bool = False
    # 指定时点生成研判，如 "2026-09-26 09:19"；今日时点即时生成不落库，历史时点回放落库记录
    as_of: Optional[str] = None


@router.get("/latest")
async def get_latest_market_review(
    service: MarketReviewService = Depends(get_market_review_service),
):
    rows = service.get_latest(limit=1)
    if not rows:
        return {"success": True, "data": None, "message": "今日尚无综合研判报告，可手动触发"}
    return {"success": True, "data": rows[0]}


@router.get("/history")
async def get_market_review_history(
    limit: int = 7,
    service: MarketReviewService = Depends(get_market_review_service),
):
    limit = max(1, min(int(limit), 30))
    return {"success": True, "data": service.get_latest(limit=limit)}


@router.post("/run")
async def run_market_review(
    req: RunMarketReviewRequest,
    service: MarketReviewService = Depends(get_market_review_service),
):
    try:
        import asyncio

        result = await asyncio.to_thread(
            service.run_analysis,
            record_date=req.record_date,
            force=req.force,
            as_of=req.as_of,
        )
        return {"success": True, "data": result}
    except MarketReviewAsOfError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc))
