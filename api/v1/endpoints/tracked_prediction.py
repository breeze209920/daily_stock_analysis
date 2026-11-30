# -*- coding: utf-8 -*-
"""
Tracked Predictions API Endpoints
"""

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from src.services.prediction_verification_service import (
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
    payload: Optional[Dict[str, Any]] = None


def _history_for_codes(codes: List[str]) -> Dict[str, List[Dict[str, Any]]]:
    """批量获取近 40 个自然日日线，用于逐周期验证。"""
    import concurrent.futures

    from src.services.stock_service import StockService

    histories: Dict[str, List[Dict[str, Any]]] = {}

    def _fetch(code: str) -> Tuple[str, List[Dict[str, Any]]]:
        try:
            history = StockService().get_history_data(code, period="daily", days=40)
            rows = list(history.get("data") or [])
            rows.sort(key=lambda item: str(item.get("date") or ""))
            return code, rows
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
            logger.warning("Failed to fetch horizon history for %s: %s", code, exc, exc_info=True)
            return code, []

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
        future_to_code = {executor.submit(_fetch, code): code for code in codes}
        for future in concurrent.futures.as_completed(future_to_code):
            code, rows = future.result()
            histories[code] = rows
    return histories


def _evaluate_horizon_forecasts(
    p: Dict[str, Any],
    bars: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """按结构化 1/3/5/7 日预测逐周期计算真实结果。"""
    payload = p.get("payload")
    if not isinstance(payload, dict):
        return {}
    forecasts = payload.get("horizon_forecasts")
    if not isinstance(forecasts, dict) or not forecasts:
        return {}
    pred_date = _as_date(p.get("prediction_date"))
    if pred_date is None:
        return {}

    eligible: List[Dict[str, Any]] = []
    for bar in bars:
        bar_date = _as_date(bar.get("date"))
        if bar_date is not None and bar_date > pred_date:
            close = float(bar.get("close") or 0.0)
            if close > 0:
                eligible.append({"date": bar_date.isoformat(), "close": close})

    results: Dict[str, Any] = {}
    for horizon_key, forecast in forecasts.items():
        if not isinstance(forecast, dict):
            continue
        digits = "".join(ch for ch in str(horizon_key) if ch.isdigit())
        if not digits:
            continue
        horizon = int(digits)
        if len(eligible) < horizon:
            continue
        actual_close = float(eligible[horizon - 1]["close"])
        predicted_close = float(forecast.get("pred_close") or 0.0)
        actual_change_pct = (
            (actual_close / float(p.get("prediction_price") or 0.0) - 1.0) * 100.0
            if float(p.get("prediction_price") or 0.0) > 0
            else 0.0
        )
        predicted_change_pct = float(forecast.get("change_pct") or 0.0)
        predicted_direction = (
            "up" if predicted_change_pct > 0.5
            else "down" if predicted_change_pct < -0.5
            else "range"
        )
        actual_direction = (
            "up" if actual_change_pct > 0.5
            else "down" if actual_change_pct < -0.5
            else "range"
        )
        interval_low = float(forecast.get("interval_low") or actual_close)
        interval_high = float(forecast.get("interval_high") or actual_close)
        results[str(horizon)] = {
            "actual_date": eligible[horizon - 1]["date"],
            "actual_close": round(actual_close, 4),
            "actual_change_pct": round(actual_change_pct, 2),
            "predicted_close": predicted_close,
            "predicted_change_pct": predicted_change_pct,
            "direction": predicted_direction,
            "direction_hit": predicted_direction == actual_direction,
            "price_error": round(predicted_close - actual_close, 4) if predicted_close > 0 else None,
            "price_error_pct": (
                round((predicted_close - actual_close) / actual_close * 100.0, 4)
                if predicted_close > 0 and actual_close > 0
                else None
            ),
            "covered_86": interval_low <= actual_close <= interval_high,
        }
    return results


def _horizon_summary(predictions: List[Dict[str, Any]]) -> Dict[str, Any]:
    buckets: Dict[str, Dict[str, Any]] = {}
    for prediction in predictions:
        payload = prediction.get("payload") or {}
        verification = payload.get("verification") if isinstance(payload, dict) else {}
        horizons = (verification or {}).get("horizons") or {}
        for horizon, item in horizons.items():
            bucket = buckets.setdefault(horizon, {"samples": 0, "hits": 0, "coverage": 0, "errors": []})
            bucket["samples"] += 1
            if item.get("direction_hit"):
                bucket["hits"] += 1
            if item.get("covered_86"):
                bucket["coverage"] += 1
            error = item.get("price_error_pct")
            if error is not None:
                bucket["errors"].append(float(error))
    return {
        f"{horizon}d": {
            "samples": values["samples"],
            "direction_accuracy": round(values["hits"] / values["samples"] * 100.0, 1)
            if values["samples"] else None,
            "coverage_86": round(values["coverage"] / values["samples"] * 100.0, 1)
            if values["samples"] else None,
            "avg_error_pct": round(sum(values["errors"]) / len(values["errors"]), 4)
            if values["errors"] else None,
        }
        for horizon, values in sorted(buckets.items(), key=lambda item: int(item[0]))
    }


def _verify_price_for_codes(codes: List[str]) -> Dict[str, float]:
    """
    获取验证基准价（收盘价优先，实时价兜底）。
    并发获取以降低耗时。
    """
    import concurrent.futures

    from src.services.stock_service import StockService

    prices: Dict[str, float] = {}
    
    def _fetch_price(code: str) -> Tuple[str, float]:
        stock_service = StockService()
        try:
            history = stock_service.get_history_data(code, period="daily", days=5)
            bars = history.get("data") or []
            if bars:
                last_close = float(bars[-1].get("close") or 0)
                if last_close > 0:
                    return code, last_close
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
            logger.warning("Failed to fetch history for %s: %s", code, e, exc_info=True)

        try:
            quote = stock_service.get_realtime_quote(code)
            price = float(quote.get("current_price", 0.0)) if quote else 0.0
            if price > 0:
                return code, price
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
            logger.warning("Failed to fetch quote for %s: %s", code, e, exc_info=True)
            
        return code, 0.0

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
        future_to_code = {executor.submit(_fetch_price, code): code for code in codes}
        for future in concurrent.futures.as_completed(future_to_code):
            c, p = future.result()
            if p > 0:
                prices[c] = p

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


def _evaluate_secondary_prediction(p: Dict[str, Any], current_price: float) -> str:
    """后期二次对账：判断是否在可入手范围内。
    返回: "tradable" (可入手) 或 "abandon" (放弃)
    看多：如果当前价相比预测价下跌超过 5%，放弃；否则可入手。
    看空：如果当前价相比预测价上涨超过 5%，放弃；否则可入手。
    震荡：偏离上下 5% 放弃。
    """
    direction = infer_prediction_direction(p.get("short_term_prediction"))
    anchor = float(p.get("prediction_price") or 0)
    
    if anchor <= 0:
        return "abandon"
        
    change_pct = (current_price - anchor) / anchor
    
    if direction == "up":
        if change_pct < -0.05:
            return "abandon"
    elif direction == "down":
        if change_pct > 0.05:
            return "abandon"
    elif direction == "range":
        if abs(change_pct) > 0.05:
            return "abandon"
            
    return "tradable"


@router.post("/")
def add_tracked_prediction(req: TrackPredictionRequest) -> Dict[str, Any]:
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
            screening_tag=req.screening_tag,
            payload=req.payload,
        )
        return record.to_dict()
    except Exception as e:
        logger.exception("Failed to add tracked prediction")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/")
def get_tracked_predictions(limit: int = 50) -> List[Dict[str, Any]]:
    try:
        db = get_db()
        return db.get_tracked_predictions(limit=limit)
    except Exception as e:
        logger.exception("Failed to get tracked predictions")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/{prediction_id}")
def delete_tracked_prediction(prediction_id: int) -> Dict[str, Any]:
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
def verify_tracked_predictions() -> Dict[str, Any]:
    try:
        db = get_db()
        predictions = db.get_tracked_predictions(limit=500)
        unverified = [p for p in predictions if not p.get("is_verified", False) or p.get("hit_status") == "pending"]
        already_verified = [p for p in predictions if p.get("is_verified", False) and p.get("hit_status") != "pending"]

        unique_codes = list({p["code"] for p in predictions})
        if not unique_codes:
            return {"status": "success", "verified_count": 0, "secondary_count": 0, "stats": compute_prediction_stats([])}

        histories = _history_for_codes(unique_codes)
        prices = {
            code: float(rows[-1].get("close") or 0.0)
            for code, rows in histories.items()
            if rows and float(rows[-1].get("close") or 0.0) > 0
        }
        missing_price_codes = [code for code in unique_codes if code not in prices]
        if missing_price_codes:
            prices.update(_verify_price_for_codes(missing_price_codes))

        verified_count = 0
        secondary_count = 0
        evaluated: List[Dict[str, Any]] = []
        
        # 1. 首次对账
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
            horizon_results = _evaluate_horizon_forecasts(p, histories.get(code) or [])
            if horizon_results:
                payload = dict(p.get("payload") or {})
                payload["verification"] = {
                    "horizons": horizon_results,
                    "verified_at": datetime.now().isoformat(timespec="seconds"),
                }
                db.update_tracked_prediction_payload(int(p["id"]), payload)
            evaluated.append(result)
            
        # 2. 二次对账（后期跟踪可入手性）
        for p in already_verified:
            code = p["code"]
            verify_price = prices.get(code, 0.0)
            if verify_price <= 0:
                continue
            secondary_status = _evaluate_secondary_prediction(p, verify_price)
            db.update_tracked_prediction_secondary_eval(
                prediction_id=p["id"],
                secondary_status=secondary_status,
                eval_price=verify_price,
            )
            secondary_count += 1
            horizon_results = _evaluate_horizon_forecasts(p, histories.get(code) or [])
            if horizon_results:
                payload = dict(p.get("payload") or {})
                payload["verification"] = {
                    "horizons": horizon_results,
                    "verified_at": datetime.now().isoformat(timespec="seconds"),
                }
                db.update_tracked_prediction_payload(int(p["id"]), payload)

        stats = compute_prediction_stats(evaluated)
        return {
            "status": "success",
            "verified_count": verified_count,
            "secondary_count": secondary_count,
            "stats": stats,
            "horizon_stats": _horizon_summary(db.get_tracked_predictions(limit=500)),
        }
    except Exception as e:
        logger.exception("Failed to verify predictions")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{prediction_id}/verify")
def verify_single_tracked_prediction(prediction_id: int) -> Dict[str, Any]:
    try:
        db = get_db()
        predictions = db.get_tracked_predictions(limit=500)
        p = next((p for p in predictions if p["id"] == prediction_id), None)
        if not p:
            raise HTTPException(status_code=404, detail="Prediction not found")

        code = p["code"]
        histories = _history_for_codes([code])
        bars = histories.get(code) or []
        verify_price = float(bars[-1].get("close") or 0.0) if bars else 0.0
        if verify_price <= 0:
            prices = _verify_price_for_codes([code])
            verify_price = prices.get(code, 0.0)
        if verify_price <= 0:
            raise HTTPException(status_code=400, detail=f"无法获取 {code} 的验证价格数据")

        pred_price = float(p["prediction_price"])
        if pred_price <= 0:
            raise HTTPException(status_code=400, detail="预测时的价格无效，无法计算涨跌")

        # 如果已经是验证完成的，则走二次验证
        if p.get("is_verified", False) and p.get("hit_status") != "pending":
            secondary_status = _evaluate_secondary_prediction(p, verify_price)
            db.update_tracked_prediction_secondary_eval(
                prediction_id=p["id"],
                secondary_status=secondary_status,
                eval_price=verify_price,
            )
            horizon_results = _evaluate_horizon_forecasts(p, bars)
            if horizon_results:
                payload = dict(p.get("payload") or {})
                payload["verification"] = {
                    "horizons": horizon_results,
                    "verified_at": datetime.now().isoformat(timespec="seconds"),
                }
                db.update_tracked_prediction_payload(int(p["id"]), payload)
            change_pct = (verify_price - float(p["prediction_price"])) / float(p["prediction_price"]) * 100
            return {
                "status": "success",
                "hit_status": p["hit_status"],
                "secondary_status": secondary_status,
                "verification_price": verify_price,
                "change_pct": round(change_pct, 2),
                "direction": infer_prediction_direction(p.get("short_term_prediction")),
                "horizon_verification": horizon_results,
                "message": f"已完成后期对账: {'仍在可入手范围' if secondary_status == 'tradable' else '已超出可入手范围，建议放弃收藏'}"
            }

        result = _evaluate_prediction(p, verify_price)
        hit_status = result["hit_status"]

        if hit_status != "pending":
            db.update_tracked_prediction_verification(
                prediction_id=p["id"],
                hit_status=hit_status,
                verification_price=verify_price,
            )
            
            # 首验完成后顺带更新一下二次验证状态
            sec_status = _evaluate_secondary_prediction(p, verify_price)
            db.update_tracked_prediction_secondary_eval(p["id"], sec_status, verify_price)
            horizon_results = _evaluate_horizon_forecasts(p, bars)
            if horizon_results:
                payload = dict(p.get("payload") or {})
                payload["verification"] = {
                    "horizons": horizon_results,
                    "verified_at": datetime.now().isoformat(timespec="seconds"),
                }
                db.update_tracked_prediction_payload(int(p["id"]), payload)
            
            return {
                "status": "success",
                "hit_status": hit_status,
                "secondary_status": sec_status,
                "verification_price": verify_price,
                "change_pct": result["change_pct"],
                "direction": result["direction"],
                "direction_correct": result["direction_correct"],
                "horizon_verification": horizon_results,
            }

        return {
            "status": "success",
            "hit_status": "pending",
            "verification_price": verify_price,
            "change_pct": result["change_pct"],
            "direction": result["direction"],
            "message": "时间或幅度不足以判定首验结果",
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to verify single prediction %s", prediction_id)
        raise HTTPException(status_code=500, detail=str(e))
