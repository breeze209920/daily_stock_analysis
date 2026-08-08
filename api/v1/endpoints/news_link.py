# -*- coding: utf-8 -*-
"""全球资讯 → 个股关联分析 API。

- GET /news-link/stocks   高影响个股聚合列表（资讯面 × 外围姿态融合信号）
- GET /news-link/stock/{code}  单只股票的资讯关联信号与明细
"""

import asyncio
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from src.services.news_stock_link import NewsStockLinkEngine

logger = logging.getLogger(__name__)

router = APIRouter()


def get_engine() -> NewsStockLinkEngine:
    return NewsStockLinkEngine()


@router.get("/stocks")
async def get_linked_stocks(
    lookback_hours: int = 24,
    min_abs_impact: float = 5.0,
    limit: int = 20,
    engine: NewsStockLinkEngine = Depends(get_engine),
):
    """近 N 小时全球资讯关联的高影响个股列表（按 |影响| 降序）。"""
    lookback_hours = max(1, min(int(lookback_hours), 168))
    min_abs_impact = max(0.0, min(float(min_abs_impact), 100.0))
    limit = max(1, min(int(limit), 100))
    try:
        result = await engine.get_stock_links(
            lookback_hours=lookback_hours,
            min_abs_impact=min_abs_impact,
            limit=limit,
        )
        return {"success": True, "data": result}
    except Exception as exc:  # noqa: BLE001
        logger.exception("[NewsLink] 高影响个股聚合失败")
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/stock/{code}")
async def get_stock_link_signal(
    code: str,
    lookback_hours: int = 48,
    engine: NewsStockLinkEngine = Depends(get_engine),
):
    """单只股票（6 位 A 股代码）的全球资讯关联信号与融合评估。"""
    code = (code or "").strip().upper()
    if not code:
        raise HTTPException(status_code=422, detail="股票代码不能为空")
    lookback_hours = max(1, min(int(lookback_hours), 168))
    try:
        result = await engine.get_stock_signal(code=code, lookback_hours=lookback_hours)
        return {"success": True, "data": result}
    except Exception as exc:  # noqa: BLE001
        logger.exception("[NewsLink] 单股信号计算失败 code=%s", code)
        raise HTTPException(status_code=500, detail=str(exc))
