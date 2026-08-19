# -*- coding: utf-8 -*-
"""
实盘对账与一致性审计 API 端点
"""

from typing import Any, Dict, Optional
from fastapi import APIRouter, Query
from src.services.live_market_audit_service import LiveMarketAuditService

router = APIRouter()
_audit_service = LiveMarketAuditService()


@router.get("/live-audit", summary="获取最新实盘与系统推演对账报告")
async def get_live_market_audit(force_refresh: bool = Query(False, description="是否强制重新运行对账比对")):
    """
    运行或获取最新实盘样本对账报告：
    - 验证买卖意图与价格预期方向一致性
    - 验证 MA60 均线硬约束
    - 验证逆势防御红利正期望
    - 验证放量大阴线一票否决
    """
    report = _audit_service.run_reconciliation()
    return report
