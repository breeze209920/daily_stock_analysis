# -*- coding: utf-8 -*-
"""
================================================================================
全链路权重评分涨跌趋势日志 API 路由
================================================================================
"""

import logging
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException, Query

from api.v1.schemas.weight_trend_logs import WeightTrendLogsResponse
from src.services.weight_trend_log_service import WeightTrendLogService

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/weight-trends", tags=["全链路权重趋势日志"])

_service: Optional[WeightTrendLogService] = None


def _get_service() -> WeightTrendLogService:
    global _service
    if _service is None:
        _service = WeightTrendLogService()
    return _service


@router.get(
    "/logs",
    response_model=WeightTrendLogsResponse,
    summary="获取全链路各环节权重评分涨跌趋势日志",
    description="支持按股票代码、维度环节、时间范围筛选，输出时序变化趋势、可视化图表数据与置顶止盈止损提醒",
)
def get_weight_trend_logs(
    stock_code: Optional[str] = Query(None, description="股票代码过滤（默认全部或输入特定代码）"),
    dimension: Optional[str] = Query(None, description="环节维度过滤"),
    time_range: str = Query("today", description="时间范围：today / 3d / 7d / all"),
    only_alerts: bool = Query(False, description="是否仅查看含预警的日志"),
    limit: int = Query(50, description="返回日志条数上限"),
) -> WeightTrendLogsResponse:
    service = _get_service()
    try:
        data = service.get_logs(
            stock_code=stock_code,
            dimension_key=dimension,
            time_range=time_range,
            only_alerts=only_alerts,
            limit=limit,
        )
        return WeightTrendLogsResponse(**data)
    except Exception as e:
        logger.error(f"获取全链路权重趋势日志失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"获取权重趋势日志失败: {str(e)}")
