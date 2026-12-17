# -*- coding: utf-8 -*-
"""影子权重的真实收益验证（旁路证据升级，纯函数 + 零 I/O）。

旁路评分账本只记录 ``score_before/score_after``（分数差）——分数差只能说明
"两套权重算出的分数不同"，**不能**说明哪套权重对真实收益更有解释力。
本模块用真实前瞻收益（``stock_return_pct``）做裁决：对同一批带真实收益的
四维分样本，分别用生产权重与影子权重算 ``composite`` 分，再各自对收益求
Spearman 秩相关（rank_ic），比较谁的 IC 更高。

设计红线：
- **纯函数、零 I/O**：不读库、不写文件、不写账本、不 import save_weights；
  输入输出都是内存映射/序列。
- **诚实降级**：样本不足 / 常量输入 / 收益缺失时 IC 返回 None，不伪造 0；
  只有两套权重的 IC 都可用且确有差异时才给出 verdict，否则"不确定"。
- **只读裁决**：结论只是"影子权重是否更准"的证据，绝不触发任何权重生效。
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Sequence

from src.quant_lab.feedback import rank_ic
from src.quant_lab.shadow_score import parse_dimensions
from src.quant_lab.strength import composite, normalize_weights

# IC 差异低于该阈值视为"无实质差异"，避免 +0.0003 这类噪声被误判为"影子更准"。
MIN_IC_DELTA = 0.01


def validate_shadow_on_returns(
    samples: Sequence[Mapping[str, Any]],
    production_weights: Mapping[str, Any],
    shadow_weights: Mapping[str, Any],
    *,
    min_delta: float = MIN_IC_DELTA,
) -> Dict[str, Any]:
    """对同一批 (scores/dimensions, next_return_pct) 样本比较两套权重的真实收益 IC。

    ``samples`` 每项形如 ``{"scores": {四维分}, "next_return_pct": 真实收益}``
    或直接是四维分映射加 ``next_return_pct``；仅四维齐全且收益有限者参与。
    """
    prod = normalize_weights(dict(production_weights))
    shadow = normalize_weights(dict(shadow_weights))
    prod_scores: List[float] = []
    shadow_scores: List[float] = []
    returns: List[float] = []

    for sample in samples or []:
        if not isinstance(sample, Mapping):
            continue
        raw = sample.get("scores") if isinstance(sample.get("scores"), Mapping) else sample
        dims = parse_dimensions(dict(raw))
        if dims is None:
            continue
        try:
            ret = float(sample.get("next_return_pct"))
        except (TypeError, ValueError):
            continue
        if ret != ret or ret in (float("inf"), float("-inf")):
            continue
        prod_scores.append(float(composite(dims, prod)["score"]))
        shadow_scores.append(float(composite(dims, shadow)["score"]))
        returns.append(ret)

    prod_ic = rank_ic(prod_scores, returns)
    shadow_ic = rank_ic(shadow_scores, returns)

    ic_delta = round(shadow_ic - prod_ic, 4) if (prod_ic is not None and shadow_ic is not None) else None
    verdict = "inconclusive"
    if ic_delta is not None:
        threshold = max(0.0, float(min_delta))
        if ic_delta > threshold:
            verdict = "shadow_better"
        elif ic_delta < -threshold:
            verdict = "production_better"
        else:
            verdict = "tie"  # 差异在噪声范围内，无实质优劣

    return {
        "samples_valid": len(returns),
        "production_ic": prod_ic,
        "shadow_ic": shadow_ic,
        "ic_delta": ic_delta,
        "min_delta": min_delta,
        "verdict": verdict,
        "weights_written": False,
        "production_weights_untouched": True,
    }


__all__ = ["MIN_IC_DELTA", "validate_shadow_on_returns"]
