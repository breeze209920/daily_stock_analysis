# -*- coding: utf-8 -*-
"""偏差反馈 → 强度权重迭代（有界、可解释、默认 dry-run）。

反馈信号由两部分组成，全部来自「预测 vs 真实」：

1. **方向命中**：某维度得分 > 50 视为看多、< 50 视为看空；与其次日真实涨跌方向比对，
   命中率显著高于/低于 50% 的维度应加权/降权；
2. **秩相关（IC）**：维度得分与次日收益的 Spearman 相关，衡量排序能力，
   与命中率互补——命中率只看方向，IC 还看强弱是否单调。

映射规则固定写死，避免每次口径漂移：

    edge     = 2 × (命中率 - 0.5)                  # [-1, 1]
    evidence = 0.7 × edge + 0.3 × IC               # [-1, 1]
    gain     = clip(evidence × 0.6, -0.6, +0.6)    # 相对先验权重的增减幅
    target   = normalize(DEFAULT_WEIGHTS × (1 + gain))
    after    = normalize((1 - learning_rate) × before + learning_rate × target)

目标权重只由证据与先验决定、不依赖当前权重，因此反复迭代等价于
``w_{n+1} = (1 - lr) × w_n + lr × target``，必然几何收敛到 ``target``；
学习率控制单轮步长，而不是改变长期落点。样本不足（默认 < 20 条方向样本）时
**不提案**，返回 before == after。
"""

from __future__ import annotations

import math
from typing import Any, Dict, Mapping, Optional, Sequence

import numpy as np

from src.quant_lab.strength import DEFAULT_WEIGHTS, DIMENSIONS, normalize_weights

MIN_DIRECTION_SAMPLES = 20
DEFAULT_LEARNING_RATE = 0.35
MAX_WEIGHT_GAIN = 0.6  # 相对先验权重最多 ±60%
MIN_DIRECTION_GAP = 5.0  # 得分与 50 的最小距离，太低视为无观点


def _rank(values: np.ndarray) -> np.ndarray:
    """平均秩（并列取平均），用于 Spearman 相关。"""
    order = np.argsort(values, kind="stable")
    ranks = np.empty(len(values), dtype=float)
    ranks[order] = np.arange(1, len(values) + 1, dtype=float)
    if len(values) > 1:
        # 处理并列：同一值取平均秩
        sorted_values = values[order]
        start = 0
        for index in range(1, len(sorted_values) + 1):
            if index == len(sorted_values) or sorted_values[index] != sorted_values[start]:
                if index - start > 1:
                    ranks[order[start:index]] = ranks[order[start:index]].mean()
                start = index
    return ranks


def _pearson(x: np.ndarray, y: np.ndarray) -> Optional[float]:
    if x.size < 2 or y.size < 2:
        return None
    if np.nanstd(x) == 0 or np.nanstd(y) == 0:
        return None
    return float(np.corrcoef(x, y)[0, 1])


def rank_ic(scores: Sequence[float], returns: Sequence[float]) -> Optional[float]:
    """Spearman 秩相关；样本不足或常量输入返回 None（不伪造 0）。"""
    pairs = [
        (float(score), float(ret))
        for score, ret in zip(scores, returns, strict=False)
        if score is not None and ret is not None
        and math.isfinite(float(score)) and math.isfinite(float(ret))
    ]
    if len(pairs) < 3:
        return None
    x = _rank(np.array([pair[0] for pair in pairs], dtype=float))
    y = _rank(np.array([pair[1] for pair in pairs], dtype=float))
    value = _pearson(x, y)
    return round(value, 4) if value is not None else None


def _dimension_evidence(
    samples: Sequence[Mapping[str, Any]], dimension: str
) -> Dict[str, Any]:
    hits = 0
    directional = 0
    for sample in samples:
        scores = sample.get("scores") or {}
        try:
            score = float(scores.get(dimension))
            ret = float(sample.get("next_return_pct"))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(score) and math.isfinite(ret)):
            continue
        if abs(score - 50.0) < MIN_DIRECTION_GAP:
            continue
        directional += 1
        if (score > 50.0 and ret > 0) or (score < 50.0 and ret < 0):
            hits += 1

    hit_rate = hits / directional if directional else None
    ic = rank_ic(
        [(sample.get("scores") or {}).get(dimension) for sample in samples],
        [sample.get("next_return_pct") for sample in samples],
    )
    return {
        "directional": directional,
        "hits": hits,
        "hit_rate_pct": round(hit_rate * 100.0, 2) if hit_rate is not None else None,
        "rank_ic": ic,
    }


def propose_weights(
    samples: Sequence[Mapping[str, Any]],
    current_weights: Mapping[str, Any],
    *,
    learning_rate: float = DEFAULT_LEARNING_RATE,
    min_direction_samples: int = MIN_DIRECTION_SAMPLES,
) -> Dict[str, Any]:
    """根据样本偏差提出新的强度权重（不落盘）。

    Returns:
        dict: ``changed`` / ``reason`` / ``before`` / ``after`` / ``dimensions`` /
        ``samples`` / ``learning_rate``。
    """
    before = normalize_weights(dict(current_weights or {}))
    rate = max(0.0, min(1.0, float(learning_rate)))
    valid_samples = [
        sample for sample in samples or []
        if sample.get("scores") and sample.get("next_return_pct") is not None
    ]

    details: Dict[str, Dict[str, Any]] = {}
    gains: Dict[str, float] = {}
    usable = 0
    for dimension in DIMENSIONS:
        evidence = _dimension_evidence(valid_samples, dimension)
        details[dimension] = evidence
        if evidence["directional"] >= min_direction_samples and evidence["hit_rate_pct"] is not None:
            usable += 1
            edge = max(-1.0, min(1.0, (evidence["hit_rate_pct"] / 100.0 - 0.5) * 2.0))
            ic = evidence["rank_ic"] if evidence["rank_ic"] is not None else 0.0
            combined = max(-1.0, min(1.0, 0.7 * edge + 0.3 * ic))
            gains[dimension] = max(-MAX_WEIGHT_GAIN, min(MAX_WEIGHT_GAIN, combined * MAX_WEIGHT_GAIN))
        else:
            gains[dimension] = 0.0

    if usable == 0:
        return {
            "changed": False,
            "reason": f"有效方向样本不足（每维需 >= {min_direction_samples} 条），本轮不提案",
            "before": before,
            "after": before,
            "dimensions": details,
            "samples": len(valid_samples),
            "learning_rate": rate,
        }

    target = normalize_weights(
        {name: DEFAULT_WEIGHTS[name] * (1.0 + gains[name]) for name in DIMENSIONS}
    )
    blended = {
        name: (1.0 - rate) * before[name] + rate * target[name]
        for name in DIMENSIONS
    }
    after = normalize_weights(blended)
    changed = any(abs(after[name] - before[name]) >= 1e-6 for name in DIMENSIONS)

    for name in DIMENSIONS:
        details[name]["gain"] = round(gains[name], 6)
        details[name]["target_weight"] = target[name]
        details[name]["delta"] = round(after[name] - before[name], 6)
        details[name]["weight_before"] = before[name]
        details[name]["weight_after"] = after[name]

    return {
        "changed": changed,
        "reason": f"按 {usable} 个维度的方向命中与秩相关逼近目标权重" if changed else "证据不足，权重保持不变",
        "before": before,
        "after": after,
        "target": target,
        "dimensions": details,
        "samples": len(valid_samples),
        "learning_rate": rate,
    }
