# -*- coding: utf-8 -*-
"""趋势评估与融合预测验证 API。

- GET /trend-eval/summary 模型可信度总览（趋势信号台账周汇总 + 分桶校准 +
  再校准建议 + 融合预测验证台账）
"""

import asyncio

from fastapi import APIRouter, Depends

from src.services.prediction_verification_service import PredictionVerificationService
from src.services.trend_evaluation_service import TrendEvaluationService

router = APIRouter()


def get_trend_eval_service() -> TrendEvaluationService:
    return TrendEvaluationService()


def get_pred_verify_service() -> PredictionVerificationService:
    return PredictionVerificationService()


@router.get("/weight-calibration")
async def get_weight_calibration(
    window_days: int = 60,
    min_samples: int = 40,
    min_delta_pp: float = 5.0,
):
    """滚动窗口式权重微调报告（短期 1 日 / 中期 5 日，只读 dry-run 口径）。

    - window_days: 滚动窗口（自然日，默认 60 ≈ 40+ 个交易日）；
    - 返回各信号维度相对基线的命中差异与有界权重步进提案（±1/±2），
      并附样本量 / 稳定性依据；落地需人工按 CLI --apply 执行。
    """
    from src.services.weight_calibration_service import WeightCalibrationService

    window_days = max(1, min(int(window_days), 180))
    service = WeightCalibrationService()
    report = await asyncio.to_thread(
        service.calibrate,
        window_days=window_days,
        min_samples=max(1, int(min_samples)),
        min_delta_pp=float(min_delta_pp),
    )
    return {"success": True, "data": report}


@router.get("/summary")
async def get_trend_eval_summary(
    weeks: int = 4,
    trend_eval: TrendEvaluationService = Depends(get_trend_eval_service),
    pred_verify: PredictionVerificationService = Depends(get_pred_verify_service),
):
    """模型可信度总览：趋势信号回放台账 + 分桶校准 + 再校准建议 + 融合预测验证。"""
    weeks = max(1, min(int(weeks), 12))

    async def _trend_eval_section() -> dict:
        return await asyncio.to_thread(trend_eval.recalibration_advice, weeks=weeks)

    async def _pred_verify_section() -> dict:
        return await asyncio.to_thread(pred_verify.compute_summary, weeks=weeks)

    trend_section, verify_section = await asyncio.gather(
        _trend_eval_section(),
        _pred_verify_section(),
    )
    return {
        "success": True,
        "data": {
            "weeks": weeks,
            "trend_eval": trend_section,
            "prediction_verification": verify_section,
        },
    }
