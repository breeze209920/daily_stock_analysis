# -*- coding: utf-8 -*-
"""影子权重提案的准入门槛（智能系统 S3，有界回流的"红绿灯"）。

S2 产出带完整审计的影子提案，但**提案 ≠ 允许生效**。本模块是纯函数判定器：
只有同时满足以下全部门槛的提案，才被判为 ``admit``（可进入 A/B 灰度对照）：

1. 提案 ``changed=True``（算法认为证据足以调整）；
2. **真实证据占比达标**：``score_sources`` 中 ``composite_proxy`` 之外的
   （dimensions/resolver）样本占比 >= ``min_real_evidence_ratio``。
   这一条直接挡住 S2 实测的"纯综合代理"数据形态——弱证据永不进灰度；
3. 有效样本量 >= ``min_samples``；
4. 方向证据显著：至少一个维度命中率偏离 50% 达到 ``min_edge_pp`` 个百分点；
5. 单维权重步长不超过 ``max_delta``（有界，防止一次跳变）；
6. 提案前后权重都在 [MIN_WEIGHT, MAX_WEIGHT] 内且归一（结构性校验）。

设计红线：
- **纯函数**：不读库、不写文件、不 import save_weights；输入输出都是映射/数据类。
- **默认保守**：默认门槛下，当前 S2 数据形态（纯代理）必然 ``admit=False``。
- **可解释**：逐条给出 ``checks`` 与 ``reasons``，每次判定有因有据、可回溯。
- **不生效**：``admit=True`` 只代表"允许进入 A/B 对照"，本模块绝不应用权重。

门槛取值变更（2026-12-17，经用户授权的治理决策）：``min_real_evidence_ratio``
从 1.0（零容忍）调整为 0.99。理由：真实生产库 6703 个样本中 6681 条为真实四维分
（99.67%），22 条因锚定日日线不足 30 根而降级代理；这 22 条经只读诊断确认**无法**
靠现有数据补齐（17 条仅 20~29 根、5 条仅 1~4 根，而 dimension_scores 硬门槛 30 根），
除非伪造数据或降低算法门槛（两者均损害证据可信度，不做）。0.99 精准容忍这 0.33%
弱证据，既不让弱证据 dominance，也让有界回流链路可实质运行；纯代理（0%）与 40%
等弱证据形态依然被拒。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional

from src.quant_lab.feedback import MIN_DIRECTION_SAMPLES
from src.quant_lab.outcome_learning import SOURCE_COMPOSITE_PROXY
from src.quant_lab.strength import DIMENSIONS, MAX_WEIGHT, MIN_WEIGHT, normalize_weights
from src.utils.numbers import finite_float

# 默认门槛（保守）。纯代理证据（0% 真实）必被拒；0.99 容忍实测 0.33% 的日线不足降级。
DEFAULT_GATE_CONFIG: Dict[str, Any] = {
    "min_samples": MIN_DIRECTION_SAMPLES,
    "min_real_evidence_ratio": 0.99,
    "min_edge_pp": 5.0,
    "max_delta": 0.15,
}


@dataclass
class GateDecision:
    """一次门槛判定的完整结论。"""

    admit: bool
    checks: Dict[str, bool] = field(default_factory=dict)
    reasons: List[str] = field(default_factory=list)
    config: Dict[str, Any] = field(default_factory=dict)
    metrics: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "admit": self.admit,
            "checks": dict(self.checks),
            "reasons": list(self.reasons),
            "config": dict(self.config),
            "metrics": dict(self.metrics),
        }


def _gate_config(config: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    merged = dict(DEFAULT_GATE_CONFIG)
    if config:
        for key in merged:
            if key in config:
                value = config[key]
                if isinstance(merged[key], int) and not isinstance(value, bool):
                    merged[key] = max(0, int(value))
                else:
                    merged[key] = float(value)
    return merged


def _real_evidence_ratio(score_sources: Any) -> float:
    """真实证据占比：非 composite_proxy 样本 / 总样本。总数为 0 视为 0。"""
    if not isinstance(score_sources, Mapping):
        return 0.0
    total = 0
    real = 0
    for source, count in score_sources.items():
        try:
            n = max(0, int(count))
        except (TypeError, ValueError):
            continue
        total += n
        if str(source) != SOURCE_COMPOSITE_PROXY:
            real += n
    return real / total if total > 0 else 0.0


def _max_hit_edge_pp(dimensions: Any) -> float:
    """各维度方向命中率偏离 50% 的最大百分点（取绝对值）。"""
    best = 0.0
    if not isinstance(dimensions, Mapping):
        return best
    for detail in dimensions.values():
        if not isinstance(detail, Mapping):
            continue
        rate = finite_float(detail.get("hit_rate_pct"))
        if rate is not None:
            best = max(best, abs(rate - 50.0))
    return best


def _weights_valid(weights: Any) -> bool:
    if not isinstance(weights, Mapping):
        return False
    try:
        normalized = normalize_weights(dict(weights))
    except Exception:  # noqa: BLE001 - 判定器对异常输入一律拒绝
        return False
    if any(abs(normalized.get(dim, 0.0) - float(weights.get(dim, -1))) > 1e-6 for dim in DIMENSIONS):
        return False
    return all(MIN_WEIGHT - 1e-9 <= normalized[dim] <= MAX_WEIGHT + 1e-9 for dim in DIMENSIONS)


def evaluate_gate(
    proposal_payload: Mapping[str, Any],
    config: Optional[Mapping[str, Any]] = None,
) -> GateDecision:
    """判定一条 S2 影子提案（含 score_sources + proposal）是否允许进入 A/B 灰度。

    ``proposal_payload`` 形如 S2 ``propose_shadow`` 的返回值：
    ``{dry_run, weights_written, samples, score_sources, proposal: {...}}``。
    """
    cfg = _gate_config(config)
    proposal = proposal_payload.get("proposal") if isinstance(proposal_payload, Mapping) else None
    if not isinstance(proposal, Mapping):
        return GateDecision(
            admit=False,
            checks={"valid_payload": False},
            reasons=["缺少有效 proposal 载荷"],
            config=cfg,
        )

    samples = int(proposal.get("samples") or 0)
    ratio = _real_evidence_ratio(proposal_payload.get("score_sources"))
    edge_pp = _max_hit_edge_pp(proposal.get("dimensions"))
    before = proposal.get("before")
    after = proposal.get("after")
    deltas: Dict[str, float] = {}
    for dim in DIMENSIONS:
        if isinstance(after, Mapping) and isinstance(before, Mapping):
            a = finite_float(after.get(dim)) or 0.0
            b = finite_float(before.get(dim)) or 0.0
            deltas[dim] = abs(a - b)
        else:
            deltas[dim] = 0.0
    max_delta = max(deltas.values()) if deltas else 0.0

    checks = {
        "changed": bool(proposal.get("changed")),
        "dry_run_only": bool(proposal_payload.get("dry_run", True))
        and not bool(proposal_payload.get("weights_written", False)),
        "real_evidence_ratio": ratio + 1e-9 >= float(cfg["min_real_evidence_ratio"]),
        "min_samples": samples >= int(cfg["min_samples"]),
        "significant_edge": edge_pp + 1e-9 >= float(cfg["min_edge_pp"]),
        "bounded_delta": max_delta + 1e-9 <= float(cfg["max_delta"]),
        "valid_weights": _weights_valid(before) and _weights_valid(after),
    }

    reason_map = {
        "changed": "提案未判定为需要变更",
        "dry_run_only": "提案非纯 dry-run（来源不可信）",
        "real_evidence_ratio": (
            f"真实分维度证据占比 {ratio:.2%} < 门槛 {float(cfg['min_real_evidence_ratio']):.0%}"
            "（纯综合代理证据不得进灰度）"
        ),
        "min_samples": f"有效样本 {samples} < 门槛 {int(cfg['min_samples'])}",
        "significant_edge": f"最大方向命中偏离 {edge_pp:.2f}pp < 门槛 {float(cfg['min_edge_pp']):.2f}pp",
        "bounded_delta": f"单维最大步长 {max_delta:.4f} > 上限 {float(cfg['max_delta']):.4f}",
        "valid_weights": "权重越界或未归一",
    }
    reasons = [text for key, ok in checks.items() if not ok for text in [reason_map[key]]]

    metrics = {
        "samples": samples,
        "real_evidence_ratio": round(ratio, 4),
        "max_hit_edge_pp": round(edge_pp, 4),
        "max_delta": round(max_delta, 6),
    }
    return GateDecision(
        admit=all(checks.values()),
        checks=checks,
        reasons=reasons,
        config=cfg,
        metrics=metrics,
    )


__all__ = ["DEFAULT_GATE_CONFIG", "GateDecision", "evaluate_gate"]
