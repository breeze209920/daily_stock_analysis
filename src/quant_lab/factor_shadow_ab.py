# -*- coding: utf-8 -*-
"""因子榜 → 影子权重 → 真实收益 A/B 对照（只证据、不生效的旁路神经）。

背景与设计动机
--------------------------------------------------------------------------
仓库已有成熟的影子 A/B 框架：

- :mod:`shadow_score` 用生产权重 / 影子权重各算一次 composite，记分数差；
- :mod:`shadow_validation` 用真实前瞻收益裁决谁的 RankIC 更高；
- :mod:`validation_history` 把裁决结果沉淀成可对比趋势。

但三者共同的**输入缺口**是：``shadow_weights``（影子权重）从哪来？当前只能人工拍，
无法回答"凭什么这套权重可能更好"。本模块用上一轮的因子榜
(:mod:`factor_miner`) 数据驱动地生成这套影子权重——把"人工拍脑袋"变成
"用真实数据挖出的因子有效性证据推导权重候选"，再喂给既有 A/B 框架裁决。

设计红线（与 quant_lab 影子体系一致）
--------------------------------------------------------------------------
- **只对照不生效**：不 import ``save_weights``、不提供 apply 入口、不碰
  ``strength_weights.json``；不改任何决策信号的 ``score`` / ``action``。
- **纯函数核心**：映射 / 证据聚合 / 权重生成 / A/B 对照全部零 I/O；账本写入
  是独立可选的显式动作，默认 ``dry_run=True``。
- **诚实降级**：证据不足（覆盖维度不够 / IC 达阈值维度太少）时返回生产权重并
  标 ``insufficient``，绝不臆造影子候选；方向对齐 IC 来自事后评估，仅作证据。
- **启发式映射透明**：因子 → 四维是语义归类（且只收录语义明确的因子），
  基本面因子与语义不明因子一律跳过；证据强度、tilt、边界全部可审计。
- **隔离新增**：本文件为全新文件，不修改任何既有模块；删除即回滚。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from src.quant_lab.ledger_io import read_jsonl_ledger
from src.quant_lab.shadow_score import score_delta
from src.quant_lab.shadow_validation import validate_shadow_on_returns
from src.quant_lab.strength import (
    DIMENSIONS,
    MAX_WEIGHT,
    MIN_WEIGHT,
    normalize_weights,
    state_dir,
)
from src.quant_lab.weight_versions import weights_hash

# ---------------------------------------------------------------------------
# 1. 因子 → 四维语义映射（只收录语义明确的因子；其余诚实跳过）
# ---------------------------------------------------------------------------
# 四维口径见 strength.DIMENSIONS：trend / momentum / volume / volatility。
# 映射是启发式语义归类，不是数学等价：
#   - momentum_* / rsi_14 直接就是动量维度；
#   - volatility_* 直接就是波动维度；
#   - turnover_* / amount_* 是量能维度；
#   - ma_deviation_* / price_position 描述价格所处趋势结构 → trend；
#   - alpha* 仅收录语义描述明确指向单一维度的（见 alpha101_factors 描述），
#     多因子混合、语义含糊的一律不收录，避免污染证据。
_FACTOR_DIMENSION: Dict[str, str] = {
    # momentum
    "momentum_5d": "momentum",
    "momentum_20d": "momentum",
    "momentum_60d": "momentum",
    "rsi_14": "momentum",
    # trend
    "ma_deviation_20": "trend",
    "price_position": "trend",
    # volume
    "turnover_20d": "volume",
    "turnover_category_factor": "volume",
    "amount_20d": "volume",
    # volatility
    "volatility_20d": "volatility",
    "volatility_60d": "volatility",
    # alpha101：仅语义明确指向单一维度者
    "alpha007": "momentum",   # 放量动量反转
    "alpha035": "momentum",   # 三维动量衰减
    "alpha043": "momentum",   # 放量下跌排名
    "alpha046": "trend",      # 曲率反转
    "alpha051": "trend",      # 曲率弱势反转
    "alpha006": "volume",     # 量价背离
    "alpha012": "volume",     # 量动价反
    "alpha026": "volume",     # 量高相关极值
    "alpha084": "trend",      # 典型价位置
}

# 方向对齐 IC 的证据强度标尺：|IC|≈0.15 视为满强度，clip 到 [-1,1]。
IC_SCALE = 0.15
# 权重偏离基线的最大幅度（tilt）；0.5 表示单维最多相对调整 ±50%（再经边界截断）。
DEFAULT_TILT = 0.5
# 单维证据 IC 低于此值视为无有效证据，该维度保持基线不动。
MIN_DIM_IC = 0.02
# 至少要有几个维度拿到有效证据才生成影子候选，否则 insufficient。
DEFAULT_MIN_COVERAGE = 2

SHADOW_AB_LEDGER_NAME = "factor_shadow_ab.jsonl"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def map_factor_to_dimension(name: Any, *, extra: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """把因子名映射到四维之一；语义不明 / 基本面因子返回 ``None``（诚实跳过）。

    ``extra`` 允许调用方注入自定义映射（同名覆盖内置），便于扩展而不改本模块。
    """
    key = str(name or "").strip()
    if not key:
        return None
    if extra and key in extra:
        dim = str(extra[key]).strip()
        return dim if dim in DIMENSIONS else None
    return _FACTOR_DIMENSION.get(key)


def _as_metric_dict(metric: Any) -> Dict[str, Any]:
    """兼容 ``FactorMetric`` 对象与 ``to_dict()`` 后的 dict 两种榜单形态。"""
    if isinstance(metric, Mapping):
        return dict(metric)
    to_dict = getattr(metric, "to_dict", None)
    if callable(to_dict):
        return dict(to_dict())
    # 退化：按属性名抓取最小字段集。
    return {
        "name": getattr(metric, "name", ""),
        "period": getattr(metric, "period", 0),
        "direction": getattr(metric, "direction", "asc"),
        "aligned_rank_ic": getattr(metric, "aligned_rank_ic", 0.0),
        "verdict": getattr(metric, "verdict", "insufficient"),
        "stable": getattr(metric, "stable", False),
    }


def aggregate_dimension_evidence(
    leaderboard: Sequence[Any],
    *,
    min_ic: float = MIN_DIM_IC,
    extra_mapping: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """从因子榜聚合每个维度的有效性证据（纯函数，零 I/O）。

    只统计 ``verdict in {usable, weak}`` 且方向对齐 IC 达 ``min_ic`` 的因子；
    ``weak`` 折半计权（与 FactorMetric.strength 口径一致）。每个维度用
    **中位数** IC 聚合，抗单个异常因子。返回结构：

    ``{"trend": {"ic": float, "n": int, "factors": [...]}, ...}``，
    未拿到有效证据的维度不出现在结果中。
    """
    buckets: Dict[str, List[Tuple[float, str]]] = {dim: [] for dim in DIMENSIONS}
    for metric in leaderboard or []:
        row = _as_metric_dict(metric)
        dim = map_factor_to_dimension(row.get("name"), extra=extra_mapping)
        if dim is None:
            continue
        verdict = str(row.get("verdict") or "")
        if verdict not in {"usable", "weak"}:
            continue
        try:
            ic = float(row.get("aligned_rank_ic"))
        except (TypeError, ValueError):
            continue
        if not np.isfinite(ic) or ic < min_ic:
            continue
        try:
            stable = bool(row.get("stable"))
        except (TypeError, ValueError):
            stable = False
        weight_factor = 1.0 if stable else 0.5
        buckets[dim].append((ic * weight_factor, str(row.get("name"))))

    evidence: Dict[str, Any] = {}
    for dim in DIMENSIONS:
        rows = buckets[dim]
        if not rows:
            continue
        ics = [value for value, _ in rows]
        evidence[dim] = {
            "ic": round(float(np.median(ics)), 6),
            "n": len(rows),
            "factors": sorted({name for _, name in rows}),
        }
    return evidence


def build_shadow_weights(
    leaderboard: Sequence[Any],
    production_weights: Optional[Mapping[str, Any]] = None,
    *,
    tilt: float = DEFAULT_TILT,
    min_ic: float = MIN_DIM_IC,
    min_coverage: int = DEFAULT_MIN_COVERAGE,
    extra_mapping: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """用因子榜证据生成影子权重候选（纯函数，零 I/O，不写任何文件）。

    算法：以生产权重为基线，对有有效证据的维度按 ``ic / IC_SCALE`` 做有界
    乘性调整（``1 + tilt * clip(ic/IC_SCALE, -1, 1)``），再经 ``normalize_weights``
    截断到 [MIN_WEIGHT, MAX_WEIGHT] 并归一；无证据维度保持基线。

    证据覆盖不足（``len(evidence) < min_coverage``）时返回生产权重并标
    ``verdict="insufficient"``，绝不臆造候选。
    """
    base = normalize_weights(dict(production_weights or {}))
    evidence = aggregate_dimension_evidence(
        leaderboard, min_ic=min_ic, extra_mapping=extra_mapping
    )
    result: Dict[str, Any] = {
        "production_weights": dict(base),
        "evidence": evidence,
        "coverage": len(evidence),
        "tilt": tilt,
        "min_ic": min_ic,
        "min_coverage": min_coverage,
        "verdict": "insufficient",
        "weights_written": False,
        "production_weights_untouched": True,
        "readonly": True,
    }
    if len(evidence) < max(1, int(min_coverage)):
        result["shadow_weights"] = dict(base)
        result["reason"] = "证据覆盖维度不足，保持生产权重，不生成影子候选"
        result["no_change"] = True
        return result

    safe_tilt = min(1.0, max(0.0, float(tilt)))
    raw: Dict[str, float] = {}
    for dim in DIMENSIONS:
        base_w = base[dim]
        if dim not in evidence:
            raw[dim] = base_w
            continue
        scaled = float(np.clip(evidence[dim]["ic"] / IC_SCALE, -1.0, 1.0))
        raw[dim] = base_w * (1.0 + safe_tilt * scaled)

    shadow = normalize_weights(raw)
    result["shadow_weights"] = shadow
    result["verdict"] = "shadow_ready"
    result["no_change"] = weights_hash(shadow) == weights_hash(base)
    result["reason"] = "数据驱动影子候选已生成，仅作对照，不生效"
    return result


def ab_compare(
    shadow_weights: Mapping[str, Any],
    production_weights: Mapping[str, Any],
    samples: Sequence[Mapping[str, Any]],
) -> Dict[str, Any]:
    """复用 ``shadow_validation`` 用真实收益裁决两套权重谁更准（纯函数，零 I/O）。

    同时对每条带四维分的样本用 ``shadow_score.score_delta`` 记分数差分布，
    给"分数差"与"收益解释力"两个视角。样本格式与 ``validate_shadow_on_returns``
    一致：``{"scores": 四维分, "next_return_pct": 真实收益}``。
    """
    prod = normalize_weights(dict(production_weights))
    shadow = normalize_weights(dict(shadow_weights))
    verdict = validate_shadow_on_returns(samples, prod, shadow)

    deltas: List[float] = []
    for sample in samples or []:
        if not isinstance(sample, Mapping):
            continue
        raw = sample.get("scores") if isinstance(sample.get("scores"), Mapping) else sample
        delta = score_delta(raw, prod, shadow)
        if delta is not None:
            deltas.append(float(delta["delta"]))
    delta_stats: Dict[str, Any] = {
        "scored_samples": len(deltas),
        "mean_delta": round(float(np.mean(deltas)), 4) if deltas else None,
    }
    return {
        "validate": dict(verdict),
        "score_delta_stats": delta_stats,
        "weights_written": False,
        "production_weights_untouched": True,
        "readonly": True,
    }


def shadow_report(
    leaderboard: Sequence[Any],
    samples: Sequence[Mapping[str, Any]],
    production_weights: Optional[Mapping[str, Any]] = None,
    *,
    tilt: float = DEFAULT_TILT,
    min_ic: float = MIN_DIM_IC,
    min_coverage: int = DEFAULT_MIN_COVERAGE,
    extra_mapping: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """端到端只读编排：因子榜 → 影子权重 → 真实收益 A/B 裁决。

    这是"把因子榜接进决策链做 A/B 对照"的一次调用入口。全程只读：
    不写生产权重、不改信号、不注册路由。返回报告自带 ``dry_run`` /
    ``weights_written=False`` / ``production_weights_untouched=True`` 标记。
    """
    proposal = build_shadow_weights(
        leaderboard,
        production_weights,
        tilt=tilt,
        min_ic=min_ic,
        min_coverage=min_coverage,
        extra_mapping=extra_mapping,
    )
    comparison = ab_compare(
        proposal["shadow_weights"],
        proposal["production_weights"],
        samples,
    )
    return {
        "proposal": proposal,
        "comparison": comparison,
        "final_verdict": comparison["validate"]["verdict"],
        "applied": False,
        "dry_run": True,
        "weights_written": False,
        "production_weights_untouched": True,
        "readonly": True,
        "recorded_at": _now_iso(),
    }


# ---------------------------------------------------------------------------
# 2. 独立旁路账本（默认 dry_run；显式关闭才写自身文件，不碰既有账本）
# ---------------------------------------------------------------------------
def _default_ledger_path() -> Path:
    return state_dir() / SHADOW_AB_LEDGER_NAME


def _proposal_identity(payload: Mapping[str, Any]) -> str:
    proposal = payload.get("proposal") if isinstance(payload.get("proposal"), Mapping) else {}
    shadow = proposal.get("shadow_weights")
    samples = payload.get("comparison", {})
    validate = samples.get("validate", {}) if isinstance(samples, Mapping) else {}
    n = validate.get("samples_valid")
    return "%s|%s|%s" % (
        weights_hash(shadow) if isinstance(shadow, dict) else "none",
        n,
        str(validate.get("verdict") or "unknown"),
    )


class FactorShadowLedger:
    """因子影子 A/B 账本（append-only；只写自身文件，默认 dry_run）。"""

    def __init__(self, ledger_path: Optional[Path] = None) -> None:
        self.ledger_path = Path(ledger_path) if ledger_path else _default_ledger_path()

    def record(self, report: Mapping[str, Any], *, dry_run: bool = True) -> Dict[str, Any]:
        """追加一条对照报告；``dry_run=True``（默认）只返回不落盘。

        幂等：同一影子权重 hash + 同样本数 + 同裁决已存在则跳过。
        """
        identity = _proposal_identity(report)
        payload = {
            "record_identity": identity,
            "recorded_at": report.get("recorded_at") or _now_iso(),
            "final_verdict": report.get("final_verdict"),
            "proposal": {
                "verdict": report.get("proposal", {}).get("verdict"),
                "shadow_weights": report.get("proposal", {}).get("shadow_weights"),
                "production_weights": report.get("proposal", {}).get("production_weights"),
                "coverage": report.get("proposal", {}).get("coverage"),
                "evidence": report.get("proposal", {}).get("evidence"),
                "no_change": report.get("proposal", {}).get("no_change"),
            },
            "comparison": report.get("comparison"),
            "dry_run": dry_run,
            "weights_written": False,
            "production_weights_untouched": True,
        }
        if dry_run:
            return {**payload, "appended": False}
        for row in self._read_all():
            if row.get("record_identity") == identity:
                return {**payload, "appended": False}
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with self.ledger_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
        return {**payload, "appended": True}

    def _read_all(self) -> List[Dict[str, Any]]:
        return read_jsonl_ledger(self.ledger_path)

    def list_records(self, *, limit: int = 50) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 500))
        rows = self._read_all()
        return list(reversed(rows[-safe_limit:]))

    def summary(self) -> Dict[str, Any]:
        """只读汇总：裁决分布、影子是否真偏离、样本积累趋势。"""
        rows = self._read_all()
        verdicts: Dict[str, int] = {}
        changed = 0
        for row in rows:
            key = str(row.get("final_verdict") or "unknown")
            verdicts[key] = verdicts.get(key, 0) + 1
            proposal = row.get("proposal") if isinstance(row.get("proposal"), Mapping) else {}
            if proposal.get("no_change") is False:
                changed += 1
        return {
            "records": len(rows),
            "verdict_counts": verdicts,
            "shadow_changed_records": changed,
            "weights_written": False,
            "production_weights_untouched": True,
        }


__all__ = [
    "IC_SCALE",
    "DEFAULT_TILT",
    "MIN_DIM_IC",
    "DEFAULT_MIN_COVERAGE",
    "SHADOW_AB_LEDGER_NAME",
    "map_factor_to_dimension",
    "aggregate_dimension_evidence",
    "build_shadow_weights",
    "ab_compare",
    "shadow_report",
    "FactorShadowLedger",
]
