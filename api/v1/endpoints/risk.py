# -*- coding: utf-8 -*-
"""
持仓风险简报接口（GET /api/v1/risk/history）

将前端 utils/positionRiskHistory.ts 的日 K 计算前移到后端：
- 历史类似案例对比 + 市场趋势评级（纯函数，含单测）
- 个股行业归属（efinance，24h 内存缓存）
K 线数据复用 kline 端点既有缓存（日线 TTL 5 分钟）+ 3 次重试链路。
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Query
from starlette.concurrency import run_in_threadpool

from api.v1.schemas.risk import (
    MarketTrendResult,
    RiskHistoryResponse,
    RiskHistoryResult,
    StockSectorInfo,
)
from data_provider.base import canonical_stock_code
from src.services.risk_history_service import (
    analyze_market_trend,
    analyze_risk_history,
    get_stock_industry,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/risk", tags=["risk"])


@router.get("/history", response_model=RiskHistoryResponse, summary="持仓风险简报（历史案例 + 市场趋势 + 行业归属）")
async def get_risk_history(
    stock_code: str = Query(..., description="股票代码，如 600519"),
    loss_pct: float = Query(..., description="当前浮盈/浮亏幅度 %（亏损为负，如 -13.44）"),
) -> RiskHistoryResponse:
    """拉取该股日 K（后端缓存）计算历史类似案例对比与市场趋势评级，并附行业归属。"""
    from api.v1.endpoints.kline import get_multi_period_kline

    code = canonical_stock_code(stock_code)
    kline_resp = await run_in_threadpool(
        get_multi_period_kline,
        stock_code=code,
        periods="day",
        with_annotations=False,
    )

    day = next((p for p in kline_resp.periods if p.period == "day"), None)
    bars = [b.model_dump() for b in (day.bars if day is not None else [])]

    history_raw = analyze_risk_history(bars, loss_pct)
    market_raw = analyze_market_trend(bars)
    sector_raw: Optional[dict] = await run_in_threadpool(get_stock_industry, code)

    return RiskHistoryResponse(
        stock_code=kline_resp.stock_code,
        stock_name=kline_resp.stock_name,
        history=RiskHistoryResult(**history_raw),
        market=MarketTrendResult(**market_raw),
        sector=StockSectorInfo(**sector_raw) if sector_raw else None,
    )
