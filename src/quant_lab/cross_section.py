# -*- coding: utf-8 -*-
"""横截面 TOP 强弱选股：当日候选竞争排序，资金只给最强的少数标的。

为什么需要这一层
----------------
逐标的门禁只回答「这只股票能不能买」，不回答「今天该买哪只」。
若所有通过门禁的标的都按各自风险预算开仓，资金会被摊薄到大量中等信号上；
横截面排序把有限的持仓槽位留给强度最高、风险最可控的候选。

设计约束
--------
- 只用当日收盘时可见的字段（强度四维、信号档位、个股基准），不读取次日数据；
- 打分公式线性可解释，不用隐藏Parameters 拟合，避免过拟合；
- 名次只决定「谁先拿持仓槽位」，不改变个股门禁与仓位风控结果。
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence


@dataclass(frozen=True)
class CrossSectionConfig:
    """横截面排序权重；默认偏向趋势与强度，波动过高扣分。"""

    top_n: int = 2                       # 单日最多新开仓标的数
    weight_strength: float = 0.55
    weight_trend: float = 0.20
    weight_momentum: float = 0.10
    weight_volume: float = 0.08
    weight_volatility: float = 0.07
    strong_buy_bonus: float = 3.0        # 信号档位加分（强买 > 买）
    vol_excess_penalty: float = 2.0      # ATR% 超过该股 p50 每 1% 的扣分
    min_rank_score: float = 55.0         # 排名分过低仍不入场（绝对下限）

    def normalized_weights(self) -> Dict[str, float]:
        raw = {
            "strength": self.weight_strength,
            "trend": self.weight_trend,
            "momentum": self.weight_momentum,
            "volume": self.weight_volume,
            "volatility": self.weight_volatility,
        }
        total = sum(max(0.0, value) for value in raw.values())
        if total <= 0:
            return {key: 0.2 for key in raw}
        return {key: max(0.0, value) / total for key, value in raw.items()}


@dataclass
class Candidate:
    """一只通过个股门禁的候选（已含仓位与止损结果）。"""

    code: str
    strength_score: float
    dimensions: Mapping[str, float]
    signal_action: str
    atr_pct: float
    atr_p50: float
    shares: int
    stop_pct: float
    take_profit_pct: float
    risk_amount: float
    extras: Mapping[str, Any] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.extras is None:
            self.extras = {}


@dataclass
class RankedCandidate:
    code: str
    rank_score: float
    selected: bool
    reasons: List[str]
    breakdown: Dict[str, float]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _finite(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return float(default)
    return result if math.isfinite(result) else float(default)


def score_candidate(candidate: Candidate, cfg: CrossSectionConfig = CrossSectionConfig()) -> RankedCandidate:
    """给单个候选打分；分数只由当日已知字段决定。"""
    weights = cfg.normalized_weights()
    dims = candidate.dimensions or {}
    breakdown = {
        "strength": _finite(candidate.strength_score, 50.0) * weights["strength"],
        "trend": _finite(dims.get("trend"), 50.0) * weights["trend"],
        "momentum": _finite(dims.get("momentum"), 50.0) * weights["momentum"],
        "volume": _finite(dims.get("volume"), 50.0) * weights["volume"],
        "volatility": _finite(dims.get("volatility"), 50.0) * weights["volatility"],
    }
    score = float(sum(breakdown.values()))
    reasons: List[str] = []

    if str(candidate.signal_action).lower() == "strong_buy":
        score += cfg.strong_buy_bonus
        breakdown["signal_bonus"] = cfg.strong_buy_bonus
    else:
        breakdown["signal_bonus"] = 0.0

    atr_pct = _finite(candidate.atr_pct)
    atr_p50 = _finite(candidate.atr_p50, atr_pct)
    excess = max(0.0, atr_pct - atr_p50)
    penalty = min(15.0, excess * cfg.vol_excess_penalty)
    score -= penalty
    breakdown["vol_excess_penalty"] = -round(penalty, 3)

    if score < cfg.min_rank_score:
        reasons.append(f"横截面排名分 {score:.1f} 低于绝对下限 {cfg.min_rank_score:.1f}")

    return RankedCandidate(
        code=candidate.code,
        rank_score=round(score, 3),
        selected=not reasons,
        reasons=reasons,
        breakdown={key: round(value, 3) for key, value in breakdown.items()},
    )


def rank_candidates(
    candidates: Sequence[Candidate],
    *,
    top_n: Optional[int] = None,
    cfg: CrossSectionConfig = CrossSectionConfig(),
) -> Dict[str, RankedCandidate]:
    """按排名分降序选前 ``top_n``；同分按代码保证可复现。"""
    limit = max(0, int(top_n if top_n is not None else cfg.top_n))
    scored = [score_candidate(candidate, cfg) for candidate in candidates]
    scored.sort(key=lambda item: (-item.rank_score, item.code))
    for index, item in enumerate(scored):
        if item.reasons:
            continue
        if index >= limit:
            item.selected = False
            item.reasons.append(f"横截面排名第 {index + 1} 未进前 {limit}")
    return {item.code: item for item in scored}
