# -*- coding: utf-8 -*-
"""验证台账 → 学习算法的有界桥接（智能系统 S2，打通 B2）。

把 :mod:`decision_signal_outcome_service` 落库的**真实前瞻结果**装配成
:func:`src.quant_lab.feedback.propose_weights` 可消费的样本，产出「影子权重提案」。

设计红线（与 quant_lab 既有 dry-run 基因一致）：
- **纯函数**：本模块不读库、不发网络、**不写任何文件**，尤其不触碰生产权重文件
  ``data/quant_lab/strength_weights.json``；输入输出都是普通映射，便于单测与复用。
- **诚实审计**：outcome 台账只有综合 ``score`` 与真实 ``stock_return_pct``，没有分维度强度分。
  样本的四维 ``scores`` 来源按优先级：① outcome 自带维度快照 → ② 注入的
  ``scores_resolver`` → ③ 综合分均匀代理（弱证据）。每一条都标注 ``score_source``，
  并在提案的 ``score_sources`` 分布里汇总，绝不把代理伪装成真实分维度证据。
- **口径隔离**：不同 horizon（1d/3d/5d/10d）的区间收益不可混用，按 horizon 分组分别提案。
- **护栏沿用**：样本不足（< 20 条方向样本）时 ``propose_weights`` 自己返回 changed=False，
  本模块不绕过该门槛；本模块也不提供任何「应用权重」的入口。

本模块是**增量**能力：不改动任何现有写入路径、验证逻辑或生产评分。
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from typing import Any, Callable, Dict, Mapping, Optional, Sequence, Tuple

from src.quant_lab.feedback import DEFAULT_LEARNING_RATE, propose_weights
from src.quant_lab.strength import DEFAULT_WEIGHTS, DIMENSIONS, normalize_weights
from src.utils.numbers import finite_float

# outcome 台账支持的前瞻周期（与 decision_signal_outcome_service.SUPPORTED_OUTCOME_HORIZONS 一致）。
VALID_HORIZONS: Tuple[str, ...] = ("1d", "3d", "5d", "10d")
DEFAULT_HORIZON = "5d"

# score_source 取值：真实维度快照 / 注入 resolver / 综合分弱代理。
SOURCE_DIMENSIONS = "dimensions"
SOURCE_RESOLVER = "resolver"
SOURCE_COMPOSITE_PROXY = "composite_proxy"


def _get(row: Any, key: str) -> Any:
    """同时兼容 ORM 行（属性）与普通映射。"""
    if isinstance(row, Mapping):
        return row.get(key)
    return getattr(row, key, None)


def _coerce_dimensions(raw: Any) -> Optional[dict]:
    """把任意来源的维度分规范成 ``{dim: 0-100 float}``；非法/空返回 None。"""
    if not isinstance(raw, Mapping):
        return None
    out: dict = {}
    for dim in DIMENSIONS:
        value = finite_float(raw.get(dim))
        if value is None:
            return None  # 只要有维度缺失/非法就不视为完整四维快照
        out[dim] = value
    return out or None


def signal_dimensions_resolver(outcome: Any, signal: Any) -> Optional[dict]:
    """从决策信号的真实四维分快照字段读回维度分（S4 数据前置的读侧）。

    供 :class:`OutcomeLearningService` 作为 ``scores_resolver`` 注入，让 S2 能消费
    predictor 在信号落库时透传的真实 ``{trend,momentum,volume,volatility}``。
    兼容 ORM 的 ``dimensions_json``（JSON 字符串）与字典的 ``dimensions``；
    字段缺失/损坏时返回 None，由上层按 composite_proxy 弱证据诚实降级。
    这是纯字段解析（零 I/O），不违反本模块"纯函数"红线。
    """
    raw = _get(signal, "dimensions_json") or _get(signal, "dimensions")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return None
    return _coerce_dimensions(raw)


def _composite_proxy(signal: Any) -> Optional[dict]:
    """用决策信号的综合分做**弱代理**：均匀铺到四维。

    这是降级路径而非真实证据——调用方必须在审计里如实标注 ``composite_proxy``。
    """
    score = finite_float(_get(signal, "score"))
    if score is None:
        return None
    return {dim: score for dim in DIMENSIONS}


def dimension_scores_for(
    outcome: Any,
    signal: Any = None,
    scores_resolver: Optional[Callable[[Any, Any], Any]] = None,
) -> Tuple[Optional[dict], Optional[str]]:
    """解析一条样本的四维分，返回 ``(scores, source)``。

    优先级：outcome 自带维度快照 → 注入的 ``scores_resolver`` → 综合分弱代理。
    resolver 抛错按"无结果"降级，不中断整批装配。
    """
    direct = _coerce_dimensions(
        _get(outcome, "scores") or _get(outcome, "dimensions")
    )
    if direct is not None:
        return direct, SOURCE_DIMENSIONS

    if scores_resolver is not None:
        try:
            resolved = _coerce_dimensions(scores_resolver(outcome, signal))
        except Exception:  # noqa: BLE001 - 注入 resolver 失败按降级处理并留痕
            resolved = None
        if resolved is not None:
            return resolved, SOURCE_RESOLVER

    proxy = _composite_proxy(signal) or _composite_proxy(outcome)
    if proxy is not None:
        return proxy, SOURCE_COMPOSITE_PROXY

    return None, None


def build_sample(
    outcome: Any,
    signal: Any = None,
    scores_resolver: Optional[Callable[[Any, Any], Any]] = None,
) -> Optional[dict]:
    """把一条 outcome（+ 关联 signal）装配成 ``propose_weights`` 样本。

    返回 None 表示不可消费：缺真实收益、缺可用分维度证据。
    """
    next_return = finite_float(_get(outcome, "stock_return_pct"))
    if next_return is None:
        return None
    scores, source = dimension_scores_for(outcome, signal, scores_resolver)
    if scores is None or source is None:
        return None
    horizon = str(_get(outcome, "horizon") or DEFAULT_HORIZON).strip().lower()
    return {
        "scores": scores,
        "next_return_pct": next_return,
        "prediction_id": str(
            _get(outcome, "prediction_id") or _get(signal, "prediction_id") or ""
        ),
        "signal_id": _get(outcome, "signal_id"),
        "horizon": horizon,
        "score_source": source,
        "outcome": _get(outcome, "outcome"),
        "direction_correct": _get(outcome, "direction_correct"),
    }


def build_samples_by_horizon(
    outcomes: Sequence[Any],
    signals_by_id: Mapping[int, Any],
    scores_resolver: Optional[Callable[[Any, Any], Any]] = None,
    *,
    horizon: Optional[str] = None,
) -> Tuple[Dict[str, list], dict]:
    """装配样本并按 horizon 分组，避免不同周期收益混算。

    ``signals_by_id`` 以 ``signal_id`` 为键；缺失关联 signal 时仍尝试用 outcome 自身字段。
    """
    grouped: dict = defaultdict(list)
    skipped_no_return = 0
    skipped_no_scores = 0
    expected = {horizon} if horizon else set(VALID_HORIZONS)

    for outcome in outcomes:
        h = str(_get(outcome, "horizon") or DEFAULT_HORIZON).strip().lower()
        if h not in expected:
            continue
        signal = signals_by_id.get(_get(outcome, "signal_id"))
        sample = build_sample(outcome, signal, scores_resolver)
        if sample is None:
            if finite_float(_get(outcome, "stock_return_pct")) is None:
                skipped_no_return += 1
            else:
                skipped_no_scores += 1
            continue
        grouped[h].append(sample)

    audit = {
        "outcomes_seen": len(outcomes),
        "samples_built": sum(len(v) for v in grouped.values()),
        "skipped_no_return": skipped_no_return,
        "skipped_no_scores": skipped_no_scores,
    }
    return dict(grouped), audit


def propose_shadow(
    samples: Sequence[Mapping[str, Any]],
    current_weights: Optional[Mapping[str, float]] = None,
    *,
    learning_rate: float = DEFAULT_LEARNING_RATE,
) -> dict:
    """产出影子权重提案——**不落盘、不改生产权重、不提供应用入口**。

    在 ``propose_weights`` 结果上附加可审计字段：dry_run 标记、分数来源分布、
    与生产权重文件的明确隔离说明。样本不足时沿用 ``propose_weights`` 的护栏。
    """
    before = normalize_weights(dict(current_weights or DEFAULT_WEIGHTS))
    proposal = propose_weights(samples, before, learning_rate=learning_rate)
    sources = Counter(str(s.get("score_source") or "unknown") for s in samples)
    return {
        "dry_run": True,
        "weights_written": False,
        "production_weights_untouched": True,
        "samples": proposal.get("samples", len(samples)),
        "score_sources": dict(sources),
        "proposal": proposal,
    }


__all__ = [
    "DEFAULT_HORIZON",
    "SOURCE_COMPOSITE_PROXY",
    "SOURCE_DIMENSIONS",
    "SOURCE_RESOLVER",
    "VALID_HORIZONS",
    "build_sample",
    "build_samples_by_horizon",
    "dimension_scores_for",
    "propose_shadow",
    "signal_dimensions_resolver",
]
