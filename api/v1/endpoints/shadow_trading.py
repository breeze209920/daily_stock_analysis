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

@router.delete("/dock/predictions/all")
def clear_all_dock_items() -> Dict[str, Any]:
    """
    一键清空 DOCK 全部卡片：active 持仓(LockedStock) + 全部预测(TrackedPrediction)。

    与逐张卡片「移出持仓预测」的行为一致（持仓卡删 locked_stock、预测卡删 tracked_prediction）；
    已 unlocked 的历史持仓与结算记录不受影响。放在 /{prediction_id} 之前避免被 int 路由截获。
    """
    try:
        from src.storage import DatabaseManager
        from src.repositories.locked_stock_repo import LockedStockRepository
        db = DatabaseManager.get_instance()
        deleted_predictions = db.delete_all_tracked_predictions()
        deleted_locked = LockedStockRepository().delete_all_active_stocks()
        return {
            "status": "success",
            "deleted_predictions": deleted_predictions,
            "deleted_locked_stocks": deleted_locked,
            "message": f"已清空 {deleted_locked} 只持仓卡与 {deleted_predictions} 条预测卡",
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.delete("/dock/predictions/by-code/{code}")
def delete_dock_predictions_by_code(code: str) -> Dict[str, Any]:
    """
    按股票代码删除该代码全部盘中预测(TrackedPrediction)。

    DOCK 每只股票只展示最新一条，单删某个 id 后同代码旧行会在刷新后重新出现，
    用户反复点击进而命中 404。这里按代码一次清理，幂等：无记录也返回 success。
    """
    try:
        from src.storage import DatabaseManager
        db = DatabaseManager.get_instance()
        deleted = db.delete_tracked_predictions_by_code(code)
        return {
            "status": "success",
            "deleted": deleted,
            "message": f"股票 {code} 的预测记录已清理 {deleted} 条",
        }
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
