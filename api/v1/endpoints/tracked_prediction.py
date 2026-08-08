# -*- coding: utf-8 -*-
"""
Tracked Predictions API Endpoints
"""

import logging
from datetime import date
from typing import List, Dict, Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from src.services.prediction_verification import (
    _as_date,
    classify_prediction_outcome,
    compute_prediction_stats,
    infer_prediction_direction,
)
from src.storage import get_db

logger = logging.getLogger(__name__)

router = APIRouter()

class TrackPredictionRequest(BaseModel):
    code: str
    name: str
    prediction_price: float
    prediction_score: float
    short_term_prediction: str
    mid_term_prediction: str
    reason: str
    screening_tag: Optional[str] = None


def _verify_price_for_codes(codes: List[str]) -> Dict[str, float]:
    """
    获取验证基准价（收盘价优先，实时价兜底）。

    统一通过 StockService 获取，优先使用最近一个交易日收盘价，
    避免盘中实时价造成验证噪声；取不到收盘价时退回实时价。
    """
    from src.services.stock_service import StockService

    stock_service = StockService()
    prices: Dict[str, float] = {}
    for code in codes:
        try:
            history = stock_service.get_history_data(code, period="daily", days=5)
            bars = history.get("data") or []
            if bars:
                last_close = float(bars[-1].get("close") or 0)
                if last_close > 0:
                    prices[code] = last_close
                    continue
        except Exception as e:
            logger.warning("Failed to fetch history for %s: %s", code, e)

        # 兜底：实时行情
        try:
            quote = stock_service.get_realtime_quote(code)
            price = float(quote.get("current_price", 0.0)) if quote else 0.0
            if price > 0:
                prices[code] = price
        except Exception as e:
            logger.warning("Failed to fetch quote for %s: %s", code, e)
    return prices


def _evaluate_prediction(p: Dict[str, Any], verify_price: float) -> Dict[str, Any]:
    """单条预测判定，返回判定结果与方向信息。

    - 验证窗口按交易日计数（节假日不计），避免自然日虚增时长；
    - range（震荡）方向按“实际涨跌幅落在窄幅区间内”判定方向正确。
    """
    from src.core.trading_calendar import get_market_for_stock

    direction = infer_prediction_direction(p.get("short_term_prediction"))
    pred_date = _as_date(p.get("prediction_date"))
    market = get_market_for_stock(str(p.get("code") or ""))
    anchor = float(p.get("prediction_price") or 0)

    outcome = "pending"
    if pred_date is not None:
        outcome = classify_prediction_outcome(
            prediction_date=pred_date,
            anchor_price=anchor,
            verify_price=verify_price,
            direction=direction,
            use_trading_days=True,
            market=market,
        )

    change_pct = (
        round((verify_price - anchor) / anchor * 100, 2)
        if anchor > 0 else 0.0
    )

    # 方向正确性：up 需收盘上行、down 需收盘下行、range 需落在窄幅区间内
    if direction == "up":
        direction_correct = verify_price > anchor
    elif direction == "down":
        direction_correct = verify_price < anchor
    elif direction == "range":
        direction_correct = abs(change_pct) <= 0.5
    else:
        direction_correct = None

    return {
        "id": p["id"],
        "code": p["code"],
        "direction": direction,
        "hit_status": outcome,
        "verify_price": verify_price,
        "change_pct": change_pct,
        "direction_correct": direction_correct,
    }


@router.post("/")
async def add_tracked_prediction(req: TrackPredictionRequest) -> Dict[str, Any]:
    try:
        db = get_db()
        record = db.add_tracked_prediction(
            code=req.code,
            name=req.name,
            prediction_price=req.prediction_price,
            prediction_score=req.prediction_score,
            short_term_prediction=req.short_term_prediction,
            mid_term_prediction=req.mid_term_prediction,
            reason=req.reason,
            screening_tag=req.screening_tag
        )
        return record.to_dict()
    except Exception as e:
        logger.exception("Failed to add tracked prediction")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/")
async def get_tracked_predictions(limit: int = 50) -> List[Dict[str, Any]]:
    try:
        db = get_db()
        return db.get_tracked_predictions(limit=limit)
    except Exception as e:
        logger.exception("Failed to get tracked predictions")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/{prediction_id}")
async def delete_tracked_prediction(prediction_id: int) -> Dict[str, Any]:
    try:
        db = get_db()
        success = db.delete_tracked_prediction(prediction_id)
        if not success:
            raise HTTPException(status_code=404, detail="Prediction not found")
        return {"status": "success"}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to delete tracked prediction")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/verify")
async def verify_tracked_predictions() -> Dict[str, Any]:
    try:
        db = get_db()
        predictions = db.get_tracked_predictions(limit=500)
        unverified = [p for p in predictions if not p.get("is_verified", False)]

        if not unverified:
            return {"status": "success", "verified_count": 0, "stats": compute_prediction_stats([])}

        unique_codes = list({p["code"] for p in unverified})
        prices = _verify_price_for_codes(unique_codes)

        verified_count = 0
        evaluated: List[Dict[str, Any]] = []
        for p in unverified:
            code = p["code"]
            verify_price = prices.get(code, 0.0)
            if verify_price <= 0:
                continue
            result = _evaluate_prediction(p, verify_price)
            if result["hit_status"] != "pending":
                db.update_tracked_prediction_verification(
                    prediction_id=p["id"],
                    hit_status=result["hit_status"],
                    verification_price=verify_price,
                )
                verified_count += 1
            evaluated.append(result)

        stats = compute_prediction_stats(evaluated)
        return {
            "status": "success",
            "verified_count": verified_count,
            "stats": stats,
        }
    except Exception as e:
        logger.exception("Failed to verify predictions")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{prediction_id}/verify")
async def verify_single_tracked_prediction(prediction_id: int) -> Dict[str, Any]:
    try:
        db = get_db()
        predictions = db.get_tracked_predictions(limit=500)
        p = next((p for p in predictions if p["id"] == prediction_id), None)
        if not p:
            raise HTTPException(status_code=404, detail="Prediction not found")

        code = p["code"]
        prices = _verify_price_for_codes([code])
        verify_price = prices.get(code, 0.0)
        if verify_price <= 0:
            raise HTTPException(status_code=400, detail=f"无法获取 {code} 的验证价格数据")

        pred_price = float(p["prediction_price"])
        if pred_price <= 0:
            raise HTTPException(status_code=400, detail="预测时的价格无效，无法计算涨跌")

        result = _evaluate_prediction(p, verify_price)
        hit_status = result["hit_status"]

        if hit_status != "pending":
            db.update_tracked_prediction_verification(
                prediction_id=p["id"],
                hit_status=hit_status,
                verification_price=verify_price,
            )
            return {
                "status": "success",
                "hit_status": hit_status,
                "verification_price": verify_price,
                "change_pct": result["change_pct"],
                "direction": result["direction"],
                "direction_correct": result["direction_correct"],
            }

        return {
            "status": "success",
            "hit_status": "pending",
            "verification_price": verify_price,
            "change_pct": result["change_pct"],
            "direction": result["direction"],
            "message": "时间或幅度不足以判定结果",
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to verify single prediction %s", prediction_id)
        raise HTTPException(status_code=500, detail=str(e))
