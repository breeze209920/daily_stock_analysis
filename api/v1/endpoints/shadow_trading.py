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

@router.get("/dock/predictions")
def get_dock_predictions() -> Dict[str, Any]:
    """
    获取 T0 DOCK 盘中个股实时入场识别与涨跌趋势概率预测
    """
    try:
        svc = ShadowTradingService()
        return svc.get_live_predictions()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/dock/settlements")
def get_dock_settlements() -> Dict[str, Any]:
    """
    获取多维度盈亏统计与复盘结算历史数据
    """
    try:
        svc = ShadowTradingService()
        return svc.get_dock_settlement_analytics()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/dock/settle")
def trigger_dock_settle() -> Dict[str, Any]:
    """
    手动触发次日/盘后自动结算
    """
    try:
        svc = ShadowTradingService()
        return svc.trigger_dock_settlement()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.delete("/dock/settlements/all")
def clear_all_dock_settlements() -> Dict[str, Any]:
    """
    清空所有复盘结算历史数据
    """
    try:
        svc = ShadowTradingService()
        svc.clear_all_shadow_trades()
        return {"status": "success", "message": "历史复盘记录已清空"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.delete("/dock/settlements/{trade_id}")
def delete_dock_settlement(trade_id: int) -> Dict[str, Any]:
    """
    删除单条复盘结算历史数据
    """
    try:
        svc = ShadowTradingService()
        svc.delete_shadow_trade(trade_id)
        return {"status": "success", "message": f"交易记录 {trade_id} 已删除"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.delete("/dock/predictions/{prediction_id}")
def delete_dock_prediction(prediction_id: int) -> Dict[str, Any]:
    """
    删除单条盘中预测(TrackedPrediction)
    """
    try:
        from src.storage import DatabaseManager
        db = DatabaseManager.get_instance()
        success = db.delete_tracked_prediction(prediction_id)
        if not success:
            raise HTTPException(status_code=404, detail="预测记录不存在")
        return {"status": "success", "message": f"预测记录 {prediction_id} 已删除"}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
