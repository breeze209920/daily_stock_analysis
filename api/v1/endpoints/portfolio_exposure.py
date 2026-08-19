# -*- coding: utf-8 -*-
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query

from src.services.portfolio_exposure_service import PortfolioExposureService

router = APIRouter()

@router.get("/exposure")
async def get_portfolio_exposure(
    priority_filter: Optional[str] = Query(None, description="过滤标识，比如 SHADOW 或 N1")
) -> Dict[str, Any]:
    """
    获取投资组合风险敞口（行业集中度、市值分布等）。
    """
    try:
        svc = PortfolioExposureService()
        return svc.calculate_exposure(priority_filter)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
