# -*- coding: utf-8 -*-
"""
Tracked Predictions API Endpoints
"""

import logging
from typing import List, Dict, Any

from fastapi import APIRouter, HTTPException, Body
from pydantic import BaseModel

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
            reason=req.reason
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
    from src.agent_core.managers.tushare_manager import tushare_manager
    from datetime import datetime
    try:
        db = get_db()
        predictions = db.get_tracked_predictions(limit=500)
        unverified = [p for p in predictions if not p.get("is_verified", False)]
        
        if not unverified:
            return {"status": "success", "verified_count": 0}

        ts_codes_map = {}
        for p in unverified:
            ts_code = p["code"]
            if ts_code.startswith("6"):
                full_code = ts_code + ".SH"
            elif ts_code.startswith("0") or ts_code.startswith("3"):
                full_code = ts_code + ".SZ"
            elif ts_code.startswith("8") or ts_code.startswith("4"):
                full_code = ts_code + ".BJ"
            else:
                full_code = ts_code
            ts_codes_map[p["id"]] = full_code

        unique_codes = list(set(ts_codes_map.values()))
        
        # tushare_manager expects ts_codes as a list
        quotes_list = await tushare_manager.get_realtime_quote(ts_codes=unique_codes)
        quote_dict = {q["ts_code"]: q for q in quotes_list if "ts_code" in q}
        
        verified_count = 0
        for p in unverified:
            full_code = ts_codes_map[p["id"]]
            
            if full_code in quote_dict:
                current_price = float(quote_dict[full_code].get("price", 0.0))
                if current_price > 0:
                    pred_price = float(p["prediction_price"])
                    change_pct = (current_price - pred_price) / pred_price * 100
                    
                    if change_pct >= 1.0:
                        hit_status = "hit"
                    elif change_pct <= -1.0:
                        hit_status = "miss"
                    else:
                        # Consider hit if prediction was more than 1 day ago and it hasn't dropped
                        pred_date = p.get("prediction_date")
                        if pred_date:
                            if isinstance(pred_date, str):
                                try:
                                    pred_date_obj = datetime.fromisoformat(pred_date.replace('Z', '+00:00'))
                                except:
                                    pred_date_obj = datetime.now()
                            else:
                                pred_date_obj = pred_date
                                
                            days_diff = (datetime.now() - pred_date_obj.replace(tzinfo=None)).days
                            if days_diff >= 1 and change_pct > 0:
                                hit_status = "hit"
                            elif days_diff >= 1 and change_pct <= 0:
                                hit_status = "miss"
                            else:
                                hit_status = "pending"
                        else:
                            hit_status = "pending"
                    
                    if hit_status != "pending":
                        db.update_tracked_prediction_verification(
                            prediction_id=p["id"],
                            hit_status=hit_status,
                            verification_price=current_price
                        )
                        verified_count += 1
                        
        return {"status": "success", "verified_count": verified_count}
    except Exception as e:
        logger.exception("Failed to verify predictions")
        raise HTTPException(status_code=500, detail=str(e))
