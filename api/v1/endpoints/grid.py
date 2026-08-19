# -*- coding: utf-8 -*-
"""
网格交易与解套策略 API 端点

POST /api/v1/grid/generate   - 为指定股票生成动态网格策略
POST /api/v1/grid/unwinding  - 为深套持仓生成结构化解套建议
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from data_provider.base import DataFetcherManager, canonical_stock_code
from src.services.grid_strategy import GridStrategyService

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/grid", tags=["grid"])

_grid_service = GridStrategyService()


# ---------- 请求/响应 Schema ----------

class GridGenerateRequest(BaseModel):
    stock_code: str
    total_investment: float = 100000.0
    grid_levels: Optional[int] = None


class UnwindingRequest(BaseModel):
    stock_code: str
    cost_price: float
    current_price: float
    holding_shares: int
    auto_add_t0_monitor: bool = True


# ---------- 内部工具 ----------

def _fetch_daily_df(code: str, days: int = 60):
    """同步拉取日线数据（在 run_in_threadpool 中调用）"""
    try:
        dm = DataFetcherManager()
        result = dm.get_daily_data(code, days=days)
        if isinstance(result, tuple):
            df, _ = result
        else:
            df = result
        return df
    except Exception as e:
        logger.warning(f"[GridAPI] 日线数据获取失败 {code}: {e}")
        return None


# ---------- 端点 ----------

@router.post("/generate", summary="生成动态网格交易策略")
async def generate_grid(req: GridGenerateRequest):
    """
    基于 ATR 动态测算个股网格宽度，生成分档买入计划。

    - `stock_code`: 股票代码（如 600519 / AAPL）
    - `total_investment`: 总投入资金（元）
    - `grid_levels`: 网格档数（可选，默认 5 档）
    """
    code = canonical_stock_code(req.stock_code)

    df = await run_in_threadpool(_fetch_daily_df, code, 60)
    if df is None or df.empty:
        raise HTTPException(status_code=404, detail=f"无法获取 {code} 的日线数据，请稍后重试")

    try:
        current_price = float(df['close'].iloc[-1])
    except Exception:
        raise HTTPException(status_code=500, detail="价格数据解析失败")

    if req.grid_levels:
        _grid_service.default_grid_levels = max(3, min(req.grid_levels, 10))

    result = await run_in_threadpool(
        _grid_service.generate_grid_strategy,
        code, df, current_price, req.total_investment
    )
    return result


@router.post("/unwinding", summary="深套持仓解套建议（自动接入T0监控）")
async def get_unwinding_advice(req: UnwindingRequest):
    """
    针对浮亏 > 5% 的持仓，生成结构化分批解套计划。

    - 接入 KLinePredictor 日线支撑位，作为解套入场参考
    - 亏损 > 10% 时自动将股票加入 T0 分钟级高频监控
    - 返回结构化分批解套阶段计划

    `cost_price`: 持仓均价（元）
    `current_price`: 当前价格（元）
    `holding_shares`: 持仓股数
    """
    code = canonical_stock_code(req.stock_code)

    if req.cost_price <= 0 or req.current_price <= 0:
        raise HTTPException(status_code=400, detail="价格参数无效，请检查 cost_price / current_price")

    df = await run_in_threadpool(_fetch_daily_df, code, 60)
    if df is None or df.empty:
        raise HTTPException(status_code=404, detail=f"无法获取 {code} 的日线数据")

    result = await run_in_threadpool(
        _grid_service.generate_unwinding_advice,
        code, df, req.cost_price, req.current_price,
        req.holding_shares, req.auto_add_t0_monitor
    )
    return result
