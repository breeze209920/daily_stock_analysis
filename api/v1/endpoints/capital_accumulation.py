# -*- coding: utf-8 -*-
"""主力吸筹监测 API。

- ``GET /capital-accumulation/{stock_code}/zones``  吸筹区间 + 强度 + 前瞻验证 + 早期信号
- ``GET /capital-accumulation/{stock_code}/alerts`` 近期预警与回溯验证摘要

所有接口沿用 ``{"success": true, "data": ...}`` 包装。服务只读，不写业务库。
"""

from __future__ import annotations

from fastapi import APIRouter, Path, Query

from src.services.capital_accumulation import get_service

router = APIRouter()


@router.get("/{stock_code}/zones", summary="主力吸筹区间与早期信号")
def get_accumulation_zones(
    stock_code: str = Path(..., description="股票代码，如 600519 / HK00700 / AAPL"),
    limit: int = Query(default=320, ge=60, le=2000, description="日线样本根数"),
    include_realtime: bool = Query(default=True, description="是否把当日实时行情并入最后一根日线"),
    refresh: bool = Query(default=False, description="跳过进程内缓存，强制重算"),
) -> dict:
    service = get_service()
    data = service.analyze(
        stock_code,
        limit=limit,
        include_realtime=include_realtime,
        refresh=refresh,
    )
    return {"success": True, "data": data}


@router.get("/{stock_code}/alerts", summary="主力吸筹预警与回溯验证")
def get_accumulation_alerts(
    stock_code: str = Path(..., description="股票代码，如 600519 / HK00700 / AAPL"),
    limit: int = Query(default=320, ge=60, le=2000, description="日线样本根数"),
    recent: int = Query(default=5, ge=1, le=50, description="返回最近多少个已识别区间"),
) -> dict:
    service = get_service()
    data = service.analyze(stock_code, limit=limit)
    zones = data.get("zones") or []
    recent_zones = [
        {
            "start_date": zone.get("start_date"),
            "end_date": zone.get("end_date"),
            "duration_days": zone.get("duration_days"),
            "grade": zone.get("grade"),
            "strength_score": zone.get("strength_score"),
            "status": zone.get("status"),
            "verification": zone.get("verification"),
        }
        for zone in zones[-recent:]
    ]
    return {
        "success": True,
        "data": {
            "stock_code": data.get("stock_code"),
            "generated_at": data.get("generated_at"),
            "latest_date": data.get("latest_date"),
            "data_source": data.get("data_source"),
            "early_signal": data.get("early_signal"),
            "recent_zones": recent_zones,
            "stats": data.get("stats"),
        },
    }
