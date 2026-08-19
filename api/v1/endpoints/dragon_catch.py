# -*- coding: utf-8 -*-
"""
================================================================================
首板定龙头 · 绝密三招擒龙选股 API 路由
================================================================================
"""

import logging
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException

from api.v1.schemas.dragon_catch import (
    DragonCatchCustomRequest,
    DragonCatchScreenResponse,
)
from src.services.dragon_catch_service import DragonCatchService

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/dragon-catch", tags=["首板擒龙选股"])

_service: Optional[DragonCatchService] = None


def _get_service() -> DragonCatchService:
    global _service
    if _service is None:
        _service = DragonCatchService()
    return _service


# 内置代表性首板热点池（盘后/模拟环境默认池）
_SAMPLE_POOL = [
    {
        "code": "002475", "name": "立讯精密", "price": 31.5, "circ_mv": 180.0,
        "limit_up_count_6m": 4, "max_continuous_limit_1y": 2, "sector_name": "苹果概念/消费电子",
        "sector_limit_count": 4, "first_limit_time": "09:33:00", "is_one_word_limit": False,
        "break_limit_count": 0, "seal_amount": 15000.0, "day_amount": 65000.0,
    },
    {
        "code": "300750", "name": "宁德时代", "price": 195.0, "circ_mv": 650.0,
        "limit_up_count_6m": 1, "max_continuous_limit_1y": 1, "sector_name": "新能源/储能",
        "sector_limit_count": 2, "first_limit_time": "14:20:00", "is_one_word_limit": False,
        "break_limit_count": 2, "seal_amount": 2000.0, "day_amount": 120000.0,
    },
    {
        "code": "002230", "name": "科大讯飞", "price": 34.8, "circ_mv": 190.0,
        "limit_up_count_6m": 5, "max_continuous_limit_1y": 3, "sector_name": "人工智能/算力",
        "sector_limit_count": 5, "first_limit_time": "09:40:00", "is_one_word_limit": False,
        "break_limit_count": 0, "seal_amount": 12000.0, "day_amount": 58000.0,
    },
    {
        "code": "000063", "name": "中兴通讯", "price": 28.6, "circ_mv": 120.0,
        "limit_up_count_6m": 3, "max_continuous_limit_1y": 2, "sector_name": "光通信/算力网络",
        "sector_limit_count": 3, "first_limit_time": "10:10:00", "is_one_word_limit": False,
        "break_limit_count": 1, "seal_amount": 7500.0, "day_amount": 42000.0,
    },
    {
        "code": "601138", "name": "工业富联", "price": 24.2, "circ_mv": 185.0,
        "limit_up_count_6m": 4, "max_continuous_limit_1y": 2, "sector_name": "算力服务器",
        "sector_limit_count": 4, "first_limit_time": "09:36:00", "is_one_word_limit": False,
        "break_limit_count": 0, "seal_amount": 14000.0, "day_amount": 60000.0,
    },
]


@router.get(
    "/top3",
    response_model=DragonCatchScreenResponse,
    summary="获取当日最新精选的 Top 3 擒龙首板龙头",
    description="执行五步严格剔除（价格<=35、市值<=200亿、近半年涨停>=3、排除4连板、板块共振）与绝密三招打分（排除一字板、零炸板、封单比>=10%），精选最强3只龙头",
)
def get_dragon_top3() -> DragonCatchScreenResponse:
    service = _get_service()
    try:
        res = service.screen_dragon_top3(_SAMPLE_POOL)
        return DragonCatchScreenResponse(**res)
    except Exception as e:
        logger.error(f"获取擒龙 Top3 失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"获取擒龙 Top3 失败: {str(e)}")


@router.post(
    "/screen",
    response_model=DragonCatchScreenResponse,
    summary="自定义执行五步筛选与绝密三招擒龙选股",
)
def screen_dragon_custom(request: DragonCatchCustomRequest) -> DragonCatchScreenResponse:
    service = _get_service()
    try:
        pool = request.pool if request.pool is not None else _SAMPLE_POOL
        res = service.screen_dragon_top3(pool)
        return DragonCatchScreenResponse(**res)
    except Exception as e:
        logger.error(f"执行擒龙自定义选股失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"执行擒龙选股失败: {str(e)}")
