# -*- coding: utf-8 -*-
"""
================================================================================
集合竞价量化分析与早盘入场决策 API 路由
================================================================================
"""

import logging
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException, Query

from api.v1.schemas.call_auction import (
    BatchCallAuctionRequest,
    BatchCallAuctionResponse,
    CallAuctionEvaluationItem,
)
from src.services.call_auction_service import CallAuctionService

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/call-auction", tags=["集合竞价与早盘入场"])

_service: Optional[CallAuctionService] = None


def _get_service() -> CallAuctionService:
    global _service
    if _service is None:
        _service = CallAuctionService()
    return _service


@router.get(
    "/{stock_code}",
    response_model=CallAuctionEvaluationItem,
    summary="获取个股早盘集合竞价量能形态与入场加权建议",
    description="解析 9:15~9:25 竞价上下排成交量（未匹配/撮合）与 9:20~9:25 真实挂单比例，识别五大形态并给出入场加权评分",
)
def get_stock_call_auction(stock_code: str) -> CallAuctionEvaluationItem:
    service = _get_service()
    try:
        res = service.evaluate_auction(stock_code)
        return CallAuctionEvaluationItem(**res)
    except Exception as e:
        logger.error(f"评估集合竞价失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"评估集合竞价失败: {str(e)}")


@router.post(
    "/batch-evaluate",
    response_model=BatchCallAuctionResponse,
    summary="批量获取个股集合竞价形态与入场权重",
)
def batch_evaluate_call_auction(request: BatchCallAuctionRequest) -> BatchCallAuctionResponse:
    service = _get_service()
    try:
        results = service.batch_evaluate_auction(request.stock_codes)
        return BatchCallAuctionResponse(
            results={k: CallAuctionEvaluationItem(**v) for k, v in results.items()}
        )
    except Exception as e:
        logger.error(f"批量评估集合竞价失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"批量评估集合竞价失败: {str(e)}")
