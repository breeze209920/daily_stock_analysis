# -*- coding: utf-8 -*-
"""决策信号 ↔ 统一预测契约 的纯桥接（S0/S1 身份主轴）。

设计要点：
- **纯函数**：不读库、不发网络、不写文件；输入输出都是普通映射 / dataclass，便于单测与复用。
- **稳定身份**：``prediction_id_for_signal`` 只取信号的不可变身份字段（来源/市场/代码/动作/周期/来源批次），
  用 ``build_prediction_id`` 生成确定性 ID——同一判断在任何时候推导都得到同一个 ID，
  且不受 confidence / score 等可变字段影响（刷新不会改变身份）。
- **统一契约**：``envelope_from_signal`` 把决策信号表达为 :class:`PredictionEnvelope`，
  使"推理→决策"环节产出可追溯、可对账、可验证的结构化预测。

本模块是**增量**能力：不改动 Agent 编排、决策信号写入与任何现有调用路径。
"""
from __future__ import annotations

from typing import Any, Mapping

from src.services.predictors.protocol import PredictionEnvelope, build_prediction_id

# 参与 prediction_id 推导的不可变身份字段（与决策信号的去重/刷新不可变键一致）。
_IDENTITY_FIELDS = (
    "source_type",
    "market",
    "stock_code",
    "action",
    "horizon",
    "market_phase",
    "source_report_id",
    "trace_id",
)

_BULLISH_ACTIONS = frozenset({"buy", "add"})
_BEARISH_ACTIONS = frozenset({"reduce", "sell", "avoid"})


def prediction_id_for_signal(fields: Mapping[str, Any]) -> str:
    """从决策信号的身份字段生成稳定 ``prediction_id``。

    ``code`` 由 build_prediction_id 内部规范化；``bars`` 为空（决策信号不携带 K 线），
    身份差异全部放入 ``payload``。可变字段（confidence/score/status/价格等）不参与，
    确保信号刷新后 ID 不变。
    """
    payload = {key: fields.get(key) for key in _IDENTITY_FIELDS}
    return build_prediction_id(
        predictor=str(fields.get("source_type") or "decision_signal"),
        code=str(fields.get("stock_code") or ""),
        target_date=None,
        bars=(),
        payload=payload,
    )


def _get(row: Any, key: str) -> Any:
    if isinstance(row, Mapping):
        return row.get(key)
    return getattr(row, key, None)


def envelope_from_signal(signal: Any) -> PredictionEnvelope:
    """把一条决策信号（ORM row 或 dict）表达为统一预测契约。

    - 已有 ``prediction_id``（S1 落库后）直接沿用；否则按身份字段确定性推导。
    - ``direction`` 由 action 映射到 up/down，中性动作留空并置 ``abstain=True``。
    """
    code = str(_get(signal, "stock_code") or _get(signal, "code") or "")
    action = str(_get(signal, "action") or "").strip().lower()
    confidence = _get(signal, "confidence")
    try:
        confidence = float(confidence) if confidence is not None else None
    except (TypeError, ValueError):
        confidence = None

    pid = _get(signal, "prediction_id") or prediction_id_for_signal(
        {key: _get(signal, key) for key in _IDENTITY_FIELDS}
    )

    if action in _BULLISH_ACTIONS:
        direction = "up"
    elif action in _BEARISH_ACTIONS:
        direction = "down"
    else:
        direction = None

    evidence = {
        key: _get(signal, key)
        for key in ("source_type", "source_agent", "source_report_id", "trace_id", "market_phase", "horizon")
        if _get(signal, key) is not None
    }
    values = {
        key: _get(signal, key)
        for key in ("score", "target_price", "entry_low", "entry_high", "stop_loss")
        if _get(signal, key) is not None
    }

    return PredictionEnvelope(
        prediction_id=str(pid),
        predictor=str(_get(signal, "source_agent") or _get(signal, "source_type") or "decision_signal"),
        code=code,
        available=True,
        confidence=confidence,
        abstain=direction is None,
        direction=direction,
        values=values,
        evidence=evidence,
    )
