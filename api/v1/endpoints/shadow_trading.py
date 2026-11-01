# -*- coding: utf-8 -*-
from typing import Any, Dict

from fastapi import APIRouter, HTTPException

from src.services.shadow_trading_service import ShadowTradingService

router = APIRouter()

@router.get("/equity_curve")
def get_equity_curve() -> Dict[str, Any]:
    """
    获取 P2: Shadow Trading 的资金曲线 (Equity Curve) 与当前绩效指标。
    """
    try:
        svc = ShadowTradingService()
        return svc.simulate_equity_curve()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/sync")
def trigger_shadow_sync() -> Dict[str, Any]:
    """
    手动触发暗盘建仓与平仓同步。
    """
    try:
        svc = ShadowTradingService()
        svc.sync_shadow_trades_from_predictions()
        svc.sync_shadow_sells_from_predictions()
        return {"status": "success", "message": "暗盘交易同步完成"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
