# -*- coding: utf-8 -*-
"""数据层标的池 API（/api/v1/candidate-pool，按登录用户隔离）。

接口
    GET  ""        当日标的池（五维评分 + 噪音剔除，幂等生成）
    POST "/refresh" 强制重建当日标的池
"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends

from api.deps import require_platform_user
from src.stock_platform.candidate_pool import PlatformUserCandidatePoolService

router = APIRouter()

_service = PlatformUserCandidatePoolService()


@router.get("", summary="当日动态标的池（五维评分+噪音剔除）")
async def get_pool(
    actor=Depends(require_platform_user),
) -> Dict[str, Any]:
    return {"success": True, **_service.ensure_today(int(actor.id))}


@router.post("/refresh", summary="强制重建当日标的池")
async def refresh_pool(
    actor=Depends(require_platform_user),
) -> Dict[str, Any]:
    return {"success": True, **_service.refresh(int(actor.id))}
