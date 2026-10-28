# -*- coding: utf-8 -*-
"""盯盘 Agent 结果合并层：一致性校验、冲突自动消解与输出标准化。

分两步接入流水线：

1. **投票前**（``resolve_vote_conflicts``）：修正「分数与倾向不自洽」的单元，
   并把偏离共识中位数过大的极端分回拉，避免单点异常放大到四价预测；
2. **校验后**（``check_consistency`` + ``finalize``）：跨单元比对方向分歧、
   共识与四价的背离、校验质量门结论，输出统一的 ``final`` 载荷。

所有修正都可解释：每一项消解动作都会写进 ``resolved_conflicts``，不做静默改写。
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence

from src.services.monitor_agents.base import (
    BIAS_BEARISH,
    BIAS_BULLISH,
    BIAS_NEUTRAL,
    AgentOutput,
    bias_from_score,
    clamp,
)

# 与共识层保持同一投票范围。
DIRECTIONAL_KEYS = ("market", "capital", "sentiment", "breadth", "factor", "scenario", "kline")
# 极端分回拉阈值：偏离加权中位数超过该分数视为离群，回拉一半。
OUTLIER_SCORE_GAP = 25.0
# 方向分歧占比超过该值视为「跨单元不一致」，参与告警。
CONFLICT_RATIO_WARN = 0.35
# 共识与四价方向相反时的告警阈值（%）。
DIVERGENCE_PCT = 0.05


def _directional_outputs(outputs: Mapping[str, AgentOutput]) -> List[AgentOutput]:
    return [
        outputs[key] for key in DIRECTIONAL_KEYS
        if key in outputs and outputs[key].ok and outputs[key].score is not None
    ]


def _weighted_median(items: Sequence[AgentOutput]) -> Optional[float]:
    weighted = []
    for item in items:
        weight = max(1e-6, float(item.weight or 0.0) * clamp(float(item.confidence or 0.5), 0.05, 1.0))
        weighted.append((float(item.score), weight))
    if not weighted:
        return None
    weighted.sort(key=lambda pair: pair[0])
    total = sum(weight for _, weight in weighted)
    if total <= 0:
        return weighted[len(weighted) // 2][0]
    cumulative = 0.0
    for score, weight in weighted:
        cumulative += weight
        if cumulative >= total / 2.0:
            return score
    return weighted[-1][0]


def resolve_vote_conflicts(outputs: Mapping[str, AgentOutput]) -> List[Dict[str, Any]]:
    """投票前的契约修正与离群回拉；返回全部消解记录。

    该函数会就地修改 ``outputs`` 中的 ``score`` / ``bias``，调用方需在共识
    单元执行前调用，保证下游看到的是修正后的票。
    """
    resolved: List[Dict[str, Any]] = []
    items = _directional_outputs(outputs)

    # 规则 1：score 与 bias 不自洽时，以 score 为准重算倾向。
    for item in items:
        expected = bias_from_score(item.score)
        if item.bias != expected and not (
            expected == BIAS_NEUTRAL and item.bias == BIAS_NEUTRAL
        ):
            resolved.append({
                "key": item.key,
                "type": "bias_score_mismatch",
                "from": item.bias,
                "to": expected,
                "score": round(float(item.score), 2),
                "policy": "以 score 为准重算 bias",
            })
            item.bias = expected

    # 规则 2：至少 3 票且离群点不超过 1/4 时，把极端分回拉一半。
    # 若离群点本身就是少数派的大面积分歧，说明是真实多空对立，交给共识与
    # 一致性校验如实呈现，不做「多数派吞并少数派」式的改写。
    if len(items) >= 3:
        median = _weighted_median(items)
        if median is not None:
            outliers = [item for item in items if abs(float(item.score) - median) > OUTLIER_SCORE_GAP]
            allowed = max(1, len(items) // 4)
            if len(outliers) > allowed:
                resolved.append({
                    "type": "multi_outlier_skipped",
                    "count": len(outliers),
                    "median": round(float(median), 2),
                    "policy": f"离群点 {len(outliers)} 个超过上限 {allowed}，判定为真实分歧，不做回拉",
                })
                return resolved
            for item in outliers:
                gap = float(item.score) - median
                adjusted = clamp(median + gap * 0.5, 0.0, 100.0)
                resolved.append({
                    "key": item.key,
                    "type": "outlier_score_pulled",
                    "from": round(float(item.score), 2),
                    "to": round(adjusted, 2),
                    "median": round(float(median), 2),
                    "policy": "偏离加权中位数超过阈值，回拉 50%",
                })
                item.score = adjusted
                item.bias = bias_from_score(adjusted)

    return resolved


def _direction_weights(outputs: Mapping[str, AgentOutput]) -> Dict[str, float]:
    weights = {BIAS_BULLISH: 0.0, BIAS_BEARISH: 0.0, BIAS_NEUTRAL: 0.0}
    for item in _directional_outputs(outputs):
        effective = max(0.0, float(item.weight or 0.0)) * clamp(float(item.confidence or 0.5), 0.05, 1.0)
        weights[item.bias if item.bias in weights else BIAS_NEUTRAL] += effective
    return weights


def check_consistency(
    outputs: Mapping[str, AgentOutput],
    *,
    consensus: Optional[Mapping[str, Any]] = None,
    ohlc: Optional[Mapping[str, Any]] = None,
    validation: Optional[Mapping[str, Any]] = None,
    resolved: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Dict[str, Any]:
    """跨子任务一致性校验：方向分歧、契约自洽、共识与四价背离、质量门结论。"""
    conflicts: List[Dict[str, Any]] = []
    checks: Dict[str, Any] = {}

    items = _directional_outputs(outputs)
    weights = _direction_weights(outputs)
    total = weights[BIAS_BULLISH] + weights[BIAS_BEARISH]
    bullish = weights[BIAS_BULLISH]
    bearish = weights[BIAS_BEARISH]
    minority = min(bullish, bearish)
    conflict_ratio = round(minority / total, 4) if total > 0 else 0.0
    checks["directional_votes"] = len(items)
    checks["bullish_weight"] = round(bullish, 4)
    checks["bearish_weight"] = round(bearish, 4)
    checks["conflict_ratio"] = conflict_ratio

    if total > 0 and conflict_ratio > CONFLICT_RATIO_WARN:
        conflicts.append({
            "type": "direction_split",
            "severity": "warn",
            "detail": (
                f"多空票权对立：看多 {bullish:.3f} / 看空 {bearish:.3f}，"
                f"少数方占比 {conflict_ratio * 100:.0f}%"
            ),
        })

    # 契约自洽：方向性单元报 ok 却没有 score。
    broken = [
        key for key in DIRECTIONAL_KEYS
        if key in outputs and outputs[key].ok and outputs[key].score is None
    ]
    checks["contract_violations"] = broken
    if broken:
        conflicts.append({
            "type": "contract_violation",
            "severity": "error",
            "keys": broken,
            "detail": f"单元 {','.join(broken)} 状态为 ok 但缺少 score",
        })

    # 共识与四价的背离：四价涨跌方向与共识方向相反。
    consensus = consensus or {}
    ohlc = ohlc or {}
    bias = str(consensus.get("bias") or BIAS_NEUTRAL)
    change_pct = ohlc.get("change_pct")
    divergence = None
    if isinstance(change_pct, (int, float)) and bias in (BIAS_BULLISH, BIAS_BEARISH):
        divergence = (bias == BIAS_BULLISH and float(change_pct) < -DIVERGENCE_PCT) or (
            bias == BIAS_BEARISH and float(change_pct) > DIVERGENCE_PCT
        )
    checks["consensus_ohlc_divergence"] = bool(divergence)
    if divergence:
        conflicts.append({
            "type": "consensus_ohlc_divergence",
            "severity": "warn",
            "detail": f"共识倾向 {bias}，但四价涨跌 {float(change_pct):+.2f}% 方向相反",
        })

    agreement = consensus.get("agreement")
    checks["agreement"] = agreement
    if isinstance(agreement, (int, float)) and float(agreement) < 0.45:
        conflicts.append({
            "type": "low_agreement",
            "severity": "warn",
            "detail": f"共识一致度仅 {float(agreement) * 100:.0f}%，方向置信不足",
        })

    verdict = (validation or {}).get("verdict")
    checks["verdict"] = verdict
    if verdict == "reject":
        conflicts.append({
            "type": "validator_reject",
            "severity": "critical",
            "detail": "质量门判定 reject，本次四价不得作为有效预测展示",
        })
    if not items:
        conflicts.append({
            "type": "no_participation",
            "severity": "critical",
            "detail": "没有可用的方向性单元，共识不成立",
        })

    return {
        "conflict_ratio": conflict_ratio,
        "conflicts": conflicts,
        "checks": checks,
        "resolved_conflicts": list(resolved or []),
        "resolved_count": len(list(resolved or [])),
        "conflict_count": len(conflicts),
    }


def finalize(payload: Mapping[str, Any]) -> Dict[str, Any]:
    """把链路结果标准化为 ``final`` 字段：唯一入口、唯一结论、唯一四价。

    保留原有顶层字段做向后兼容，``final`` 只是新增的稳定消费面。
    """
    summary = payload.get("summary") or {}
    consensus = payload.get("consensus") or {}
    ohlc = payload.get("ohlc") or {}
    validation = payload.get("validation") or {}
    consistency = payload.get("consistency") or {}

    final_ohlc = None
    if ohlc:
        final_ohlc = {
            key: ohlc.get(key)
            for key in ("prev_close", "open", "high", "low", "close", "change_pct", "valid")
        }
    confidence = consensus.get("confidence")
    if confidence is None:
        confidence = summary.get("confidence")
    return {
        "algorithm_version": 2,
        "status": summary.get("overall"),
        "bias": consensus.get("bias") or BIAS_NEUTRAL,
        "score": consensus.get("score"),
        "confidence": round(float(confidence or 0.0), 3),
        "ohlc": final_ohlc,
        "quality": {
            "verdict": validation.get("verdict"),
            "issues": list(validation.get("issues") or []),
            "warnings": list(validation.get("warnings") or []),
        },
        "consistency": {
            "conflict_ratio": consistency.get("conflict_ratio", 0.0),
            "conflict_count": consistency.get("conflict_count", 0),
            "resolved_count": consistency.get("resolved_count", 0),
        },
    }
