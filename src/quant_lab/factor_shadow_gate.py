# -*- coding: utf-8 -*-
"""因子影子权重的证据充分度裁决门（纯函数，只裁决不生效）。

与 :mod:`weight_gate` 的职责边界（务必分清，勿混为一谈）
--------------------------------------------------------------------------
- ``weight_gate``：判定**一条 S2 提案**能否进入 A/B 灰度（提案准入，输入是单条提案）；
- 本模块：判定**一批已积累的 A/B 证据**是否充分到值得提交人工治理评审
  （证据充分度，输入是账本历史记录）。它是"要不要升级决策"的门，不是"能否生效"的门。

裁决依据（全部来自真实收益 A/B 的客观指标，不含主观判断）
--------------------------------------------------------------------------
1. 有效记录数 >= ``min_records``（避免单次偶然）；
2. 累计有效样本 >= ``min_samples``（避免小样本噪声）；
3. 存在 ``|ic_delta| >= min_delta`` 的实质差异记录（全 tie 则无结论）；
4. 实质差异记录的方向一致性 >= ``min_consistency``（避免方向摇摆）；
5. 方向为影子占优时，才标 ``escalate_ready=True``（建议人工复核是否推进受控灰度）。

设计红线
--------------------------------------------------------------------------
- **纯函数、零 I/O**：不读库、不写文件、不 import save_weights；输入输出都是内存结构。
- **只裁决不生效**：``escalate_ready=True`` 仅表示"建议人工复核"，本模块绝不应用权重、
  不改生产权重、不改决策信号 score/action、不注册任何路由。
- **诚实降级**：记录不足 / 样本不足 / 方向摇摆 / 全 tie 一律给出对应保守结论，不臆造方向。
- **可解释**：逐条给出 checks、reasons、metrics，每次判定可回溯。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence

from src.quant_lab.shadow_validation import MIN_IC_DELTA
from src.utils.numbers import finite_float

# 默认门槛（保守）：至少 3 轮独立证据、累计 300 样本、方向一致 >= 0.8。
DEFAULT_EVIDENCE_CONFIG: Dict[str, Any] = {
    "min_records": 3,
    "min_samples": 300,
    "min_delta": MIN_IC_DELTA,
    "min_consistency": 0.8,
}

_LEVELS = {
    "insufficient",
    "tie",
    "favor_production",
    "favor_shadow",
    "escalate_ready",
}


@dataclass
class EvidenceDecision:
    """一次证据充分度裁决的完整结论。"""

    level: str
    escalate_ready: bool
    checks: Dict[str, bool] = field(default_factory=dict)
    reasons: List[str] = field(default_factory=list)
    metrics: Dict[str, Any] = field(default_factory=dict)
    config: Dict[str, Any] = field(default_factory=dict)
    next_action: str = ""
    weights_written: bool = False
    production_weights_untouched: bool = True
    readonly: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "level": self.level,
            "escalate_ready": self.escalate_ready,
            "checks": dict(self.checks),
            "reasons": list(self.reasons),
            "metrics": dict(self.metrics),
            "config": dict(self.config),
            "next_action": self.next_action,
            "weights_written": self.weights_written,
            "production_weights_untouched": self.production_weights_untouched,
            "readonly": self.readonly,
        }


def _evidence_config(config: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    merged = dict(DEFAULT_EVIDENCE_CONFIG)
    if config:
        for key in merged:
            if key not in config:
                continue
            value = config[key]
            if key in {"min_records", "min_samples"}:
                merged[key] = max(0, int(value))
            else:
                merged[key] = max(0.0, float(value))
    return merged


def _extract_reading(record: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """从一条账本记录/报告抽取可比标量：ic_delta / samples_valid / verdict。

    兼容两种形态：
    - ``FactorShadowLedger`` 落盘记录：``comparison.validate.{...}``；
    - ``shadow_report`` 直接返回：同样 ``comparison.validate.{...}``（首选）。
    """
    if not isinstance(record, Mapping):
        return None
    comparison = record.get("comparison")
    validate = comparison.get("validate") if isinstance(comparison, Mapping) else None
    if not isinstance(validate, Mapping):
        # 退化：直接就是 validate 结构
        validate = record if "ic_delta" in record else None
    if not isinstance(validate, Mapping):
        return None
    delta = finite_float(validate.get("ic_delta"))
    if delta is None:
        return None
    samples = finite_float(validate.get("samples_valid"))
    n = max(0, int(samples)) if samples is not None else 0
    return {
        "ic_delta": float(delta),
        "samples_valid": n,
        "verdict": str(validate.get("verdict") or record.get("final_verdict") or "unknown"),
    }


def evaluate_evidence(
    records: Sequence[Mapping[str, Any]],
    config: Optional[Mapping[str, Any]] = None,
    *,
    now: Optional[str] = None,
) -> EvidenceDecision:
    """对一批已积累的因子影子 A/B 证据做充分度裁决（纯函数，零 I/O）。

    ``records`` 每项为 ``FactorShadowLedger`` 的历史记录或 ``shadow_report`` 报告。
    """
    cfg = _evidence_config(config)
    readings = [r for r in (_extract_reading(x) for x in (records or [])) if r is not None]
    n_records = len(readings)
    total_samples = sum(r["samples_valid"] for r in readings)

    min_delta = float(cfg["min_delta"])
    meaningful = [r for r in readings if abs(r["ic_delta"]) >= min_delta]
    pos = [r for r in meaningful if r["ic_delta"] > 0]
    neg = [r for r in meaningful if r["ic_delta"] < 0]
    dominant_n = max(len(pos), len(neg))
    consistency = dominant_n / len(meaningful) if meaningful else 0.0
    direction = "shadow" if len(pos) > len(neg) else ("production" if len(neg) > len(pos) else "none")

    weighted_sum = sum(r["ic_delta"] * r["samples_valid"] for r in readings)
    weighted_delta = weighted_sum / total_samples if total_samples > 0 else 0.0

    checks = {
        "enough_records": n_records >= int(cfg["min_records"]),
        "enough_samples": total_samples >= int(cfg["min_samples"]),
        "has_material_delta": len(meaningful) > 0,
        "consistent_direction": consistency + 1e-9 >= float(cfg["min_consistency"]),
        "favor_shadow": direction == "shadow",
    }
    metrics = {
        "records": n_records,
        "total_samples": total_samples,
        "meaningful_records": len(meaningful),
        "positive_records": len(pos),
        "negative_records": len(neg),
        "consistency": round(consistency, 4),
        "direction": direction,
        "weighted_delta": round(weighted_delta, 6),
        "delta_series": [round(r["ic_delta"], 6) for r in readings],
    }

    reason_map = {
        "enough_records": f"有效证据记录 {n_records} < 门槛 {int(cfg['min_records'])}",
        "enough_samples": f"累计有效样本 {total_samples} < 门槛 {int(cfg['min_samples'])}",
        "has_material_delta": f"所有 |ic_delta| < {min_delta}，无实质差异",
        "consistent_direction": f"方向一致性 {consistency:.2%} < 门槛 {float(cfg['min_consistency']):.0%}",
        "favor_shadow": "实质差异方向为生产权重占优（影子未占优）",
    }

    # 分层裁决：先判充分度，再判方向。
    if not checks["enough_records"] or not checks["enough_samples"]:
        level = "insufficient"
        reasons = [reason_map[k] for k in ("enough_records", "enough_samples") if not checks[k]]
        next_action = "继续积累 A/B 证据：定期运行周期验证并记录账本"
    elif not checks["has_material_delta"] or not checks["consistent_direction"]:
        level = "tie"
        reasons = [
            reason_map[k]
            for k in ("has_material_delta", "consistent_direction")
            if not checks[k]
        ]
        next_action = "维持生产权重：证据无实质差异或方向摇摆，不构成升级理由"
    elif not checks["favor_shadow"]:
        level = "favor_production"
        reasons = [reason_map["favor_shadow"]]
        next_action = "维持生产权重：证据持续支持生产权重，无需变更"
    else:
        level = "escalate_ready"
        reasons = []
        next_action = (
            "建议人工复核：影子权重在真实收益上持续占优且证据充分，"
            "由治理决策判断是否推进受控灰度（本模块不生效）"
        )

    return EvidenceDecision(
        level=level,
        escalate_ready=level == "escalate_ready",
        checks=checks,
        reasons=reasons,
        metrics=metrics,
        config=cfg,
        next_action=next_action,
    )


__all__ = [
    "DEFAULT_EVIDENCE_CONFIG",
    "EvidenceDecision",
    "evaluate_evidence",
]
