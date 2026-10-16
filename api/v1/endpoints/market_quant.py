# -*- coding: utf-8 -*-
"""全市场量化雷达 API。"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Query

from src.services.market_quant_service import (
    get_market_quant_snapshot,
    get_market_quant_stock,
    market_quant_status,
    refresh_market_quant_snapshot,
    slice_market_quant_snapshot,
)

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/overview", summary="全市场量化统计与 Top N 榜单")
def market_quant_overview(
    top_n: int = Query(5, ge=1, le=20, description="每个榜单显示条数"),
    min_price: float | None = Query(None, ge=0, description="最低股价（元）"),
    max_price: float | None = Query(None, ge=0, description="最高股价（元）"),
    force: bool = Query(False, description="忽略缓存并重新计算"),
):
    """返回全市场次日概率、隔日价值、涨幅、成交量和振幅榜单。"""
    snapshot = get_market_quant_snapshot(force=force)
    if not snapshot.get("success"):
        return {
            "success": False,
            "error": snapshot.get("error") or snapshot.get("degraded_reason") or "全市场量化快照暂不可用",
            "status": market_quant_status(),
        }
    return slice_market_quant_snapshot(
        snapshot,
        top_n=top_n,
        min_price=min_price,
        max_price=max_price,
    )


@router.post("/refresh", summary="后台刷新全市场量化快照")
def market_quant_refresh():
    """启动后台刷新，当前请求立即返回。"""
    try:
        result = refresh_market_quant_snapshot(
            force=True,
            async_refresh=True,
            refresh_warehouse=True,
        )
        return {
            "success": True,
            "status": result.get("status") or "refreshing",
            "message": "全市场量化快照刷新已启动",
        }
    except Exception as exc:  # noqa: BLE001
        logger.exception("[MarketQuant] 刷新启动失败: %s", exc)
        return {
            "success": False,
            "status": "failed",
            "message": str(exc),
        }


@router.get("/status", summary="全市场量化快照状态")
def market_quant_status_endpoint():
    return market_quant_status()


@router.get("/stocks/{code}", summary="单只股票的全市场量化记录与关键价位")
def market_quant_stock(code: str):
    return get_market_quant_stock(code)
