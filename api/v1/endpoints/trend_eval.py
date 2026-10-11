# -*- coding: utf-8 -*-
"""趋势评估与融合预测验证 API。

- GET  /trend-eval/summary       模型可信度总览（趋势信号台账周汇总 + 分桶校准 +
  再校准建议 + 融合预测验证台账）
- POST /trend-eval/run           手动触发一次台账回放（后台线程，立即返回）
- GET  /trend-eval/run-status    查询上一轮触发状态

背景：台账回放（TrendEvaluationService.run_daily）与融合预测验证
（PredictionVerificationService.run_daily）在本部署里原本没有任何生产触发入口
（只有单测与诊断脚本调用），导致「模型可信度」长期全为 0/—。这里补一个手动触发。
股票池取自当前登录用户的平台自选（与前端「自选持仓」同一数据源）。
"""

import asyncio
import logging
import threading
from datetime import datetime
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query

from api.deps import require_platform_user
from src.services.prediction_verification_service import PredictionVerificationService
from src.services.trend_evaluation_service import TrendEvaluationService

logger = logging.getLogger(__name__)
router = APIRouter()

# 手动触发状态：进程内单飞。回放要逐只拉 250 日 K 线，这台机器只有 2 核，
# 必须防止重复点击把 CPU 打满（与 /recommendation/refresh 的 already_scanning 同思路）。
_run_lock = threading.Lock()
_run_state: Dict[str, Any] = {
    "running": False,
    "started_at": "",
    "finished_at": "",
    "user_id": None,
    "result": None,
    "error": None,
}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _record_state(**fields: Any) -> None:
    with _run_lock:
        _run_state.update(fields)


def _run_eval_background(user_id: int, force: bool, limit: Optional[int]) -> None:
    """后台线程：趋势信号台账回放 + 融合预测验证；单步失败不互相影响。"""
    trend_result: Optional[Dict[str, Any]] = None
    verify_result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    try:
        trend_result = TrendEvaluationService().run_daily(
            force=force, limit=limit, user_id=user_id
        )
    except Exception as exc:  # noqa: BLE001 - 记进状态供前端展示
        logger.exception("[TrendEval] 台账回放失败")
        error = f"台账回放失败: {exc}"
    try:
        verify_result = PredictionVerificationService().run_daily(force=force)
    except Exception as exc:  # noqa: BLE001 - 验证失败不影响台账结果
        logger.warning("[TrendEval] 融合预测验证失败: %s", exc)
        verify_result = {"error": str(exc)}
    _record_state(
        running=False,
        finished_at=_now(),
        result={"trend": trend_result, "pred_verify": verify_result},
        error=error,
    )


def get_trend_eval_service() -> TrendEvaluationService:
    return TrendEvaluationService()


def get_pred_verify_service() -> PredictionVerificationService:
    return PredictionVerificationService()


@router.post("/run")
async def run_trend_eval_now(
    force: bool = Query(False, description="忽略当日已有台账，强制重跑"),
    limit: Optional[int] = Query(None, ge=1, le=50, description="只回放前 N 只（控成本/调试用）"),
    actor=Depends(require_platform_user),
):
    """手动触发一次台账回放（后台线程，立即返回）。

    - 股票池：当前登录用户的平台自选（与前端「自选持仓」同源）；
    - 回放耗时随自选只数增长，完成后 `GET /trend-eval/summary` 即返回新数据；
    - `limit` 可只跑前 N 只，用于先把链路打通 / 观察耗时。
    """
    with _run_lock:
        if _run_state["running"]:
            return {
                "success": True,
                "status": "already_running",
                "started_at": _run_state["started_at"],
                "message": "上一轮还在回放，请稍后查看结果",
            }
        _run_state.update(
            {
                "running": True,
                "started_at": _now(),
                "finished_at": "",
                "user_id": int(actor.id),
                "result": None,
                "error": None,
            }
        )
    thread = threading.Thread(
        target=_run_eval_background,
        args=(int(actor.id), bool(force), limit),
        daemon=True,
    )
    thread.start()
    return {
        "success": True,
        "status": "started",
        "user_id": int(actor.id),
        "message": "台账回放已启动（后台运行），完成后模型可信度即会显示新数据",
    }


@router.get("/run-status")
async def get_trend_eval_run_status(actor=Depends(require_platform_user)):
    """查询上一轮手动触发的状态与结果摘要。"""
    with _run_lock:
        return {"success": True, "data": dict(_run_state)}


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
