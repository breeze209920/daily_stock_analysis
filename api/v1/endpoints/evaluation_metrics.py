# -*- coding: utf-8 -*-
"""
预测精准率评估指标聚合（只读）。

统一出口：将 `PredictionVerificationService.compute_summary` 的命中率 /
方向命中率 / 样本量等指标包一层只读信封返回，供前端面板与基线对比脚本
（scripts/eval_baseline.py）复用同一口径，避免多处各自拼装导致口径漂移。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict

from fastapi import APIRouter

from src.services.prediction_verification_service import PredictionVerificationService

logger = logging.getLogger(__name__)

router = APIRouter()

SCHEMA_VERSION = 1


def build_metrics_payload(service: PredictionVerificationService, weeks: int = 4) -> Dict[str, Any]:
    """聚合评估指标（只读，不触发任何写操作）。"""
    summary = service.compute_summary(weeks=weeks)
    return {
        "schema_version": SCHEMA_VERSION,
        "source": "prediction_verification",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "window_weeks": weeks,
        "summary": summary,
    }


@router.get("/metrics", tags=["Evaluation"], summary="预测精准率评估指标（只读）")
def evaluation_metrics() -> Dict[str, Any]:
    """返回已验证预测的累计命中率 / 方向命中率 / 样本量与待验证数。"""
    try:
        return build_metrics_payload(PredictionVerificationService())
    except Exception as exc:  # noqa: BLE001
        logger.exception("[evaluation/metrics] 聚合失败")
        return {
            "schema_version": SCHEMA_VERSION,
            "source": "prediction_verification",
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "error": f"metrics aggregation failed: {exc}",
        }
