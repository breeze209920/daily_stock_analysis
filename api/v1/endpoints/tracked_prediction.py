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
