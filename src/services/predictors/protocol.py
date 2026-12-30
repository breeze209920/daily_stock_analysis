# -*- coding: utf-8 -*-
"""Predictor 协议与结构化预测契约。"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Protocol, Sequence, runtime_checkable

from pydantic import BaseModel, Field


class PredictionContext(BaseModel):
    """预测输入：历史 bar + 最小上下文字段。"""

    code: str = Field(..., min_length=1, max_length=32)
    stock_name: Optional[str] = None
    bars: Sequence[Mapping[str, Any]] = Field(default_factory=tuple)
    target_date: Optional[str] = None
    as_of_date: Optional[str] = None
    market: str = "cn"
    mode: str = "short"
    horizon: int = 2
    extras: dict[str, Any] = Field(default_factory=dict)


class PredictionEnvelope(BaseModel):
    """统一预测输出：结构化结果 + 置信度 + 可追溯 ID。"""

    prediction_id: str
    predictor: str
    code: str
    target_date: Optional[str] = None
    available: bool = False
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    abstain: bool = True
    direction: Optional[str] = None
    values: dict[str, Any] = Field(default_factory=dict)
    evidence: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    schema_version: str = "1.0"


@dataclass(frozen=True)
class FeedbackLink:
    """prediction_id → outcome → feedback 的闭环字段映射。"""

    prediction_id: str
    outcome_table: str = "decision_signal_outcomes"
    feedback_table: str = "decision_signal_feedback"
    id_column: str = "prediction_id"
    extra: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "prediction_id": self.prediction_id,
            "outcome_table": self.outcome_table,
            "feedback_table": self.feedback_table,
            "id_column": self.id_column,
            "extra": dict(self.extra),
        }


def build_prediction_id(
    *,
    predictor: str,
    code: str,
    target_date: Optional[str],
    bars: Sequence[Mapping[str, Any]],
    payload: Optional[Mapping[str, Any]] = None,
) -> str:
    """稳定预测 ID：同输入同 ID，便于 outcome/feedback 关联。"""
    tail = bars[-8:] if len(bars) > 8 else list(bars)
    material = json.dumps(
        {
            "predictor": predictor,
            "code": str(code).strip().upper(),
            "target_date": target_date,
            "bars": [
                {key: row.get(key) for key in ("date", "trade_date", "close")}
                for row in tail
            ],
            "payload": payload or {},
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]


@runtime_checkable
class Predictor(Protocol):
    """所有预测能力的统一接口。"""

    name: str

    def predict(self, context: PredictionContext) -> PredictionEnvelope:
        ...
