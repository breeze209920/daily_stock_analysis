# -*- coding: utf-8 -*-
"""因子 Agent：多周期动量/反转/波动/量能因子的合成与历史 IC 自检。

所有因子都由同一份日线快照计算，IC 只在历史样本内估计（不使用未来数据），
用于说明「当期因子在这只标的上的解释力」，不构成收益承诺。
"""

from __future__ import annotations

import math
from typing import Any, List, Mapping, Optional, Sequence

from src.services.monitor_agents.base import (
    AgentContext,
    MonitorAgent,
    bias_from_score,
    clamp,
    momentum_pct,
    pct_change,
)


def _std(values: Sequence[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    return math.sqrt(sum((value - mean) ** 2 for value in values) / (len(values) - 1))


def _zscore(values: Sequence[float], value: Optional[float] = None) -> Optional[float]:
    if not values or len(values) < 2:
        return None
    target = values[-1] if value is None else value
    deviation = _std(values)
    if deviation <= 1e-9:
        return 0.0
    return (target - sum(values) / len(values)) / deviation


def _pearson(left: Sequence[float], right: Sequence[float]) -> Optional[float]:
    size = min(len(left), len(right))
    if size < 5:
        return None
    xs = list(left[:size])
    ys = list(right[:size])
    mean_x = sum(xs) / size
    mean_y = sum(ys) / size
    numerator = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True))
    denominator = math.sqrt(sum((x - mean_x) ** 2 for x in xs) * sum((y - mean_y) ** 2 for y in ys))
    if denominator <= 1e-12:
        return None
    return clamp(numerator / denominator, -1.0, 1.0)


def _momentum_ic(bars: List[Mapping[str, float]], horizon: int = 5, lookback: int = 5) -> Optional[float]:
    """历史样本内 IC：lookback 动量 vs 未来 horizon 收益。"""
    factors: List[float] = []
    forwards: List[float] = []
    end = len(bars) - horizon
    for index in range(lookback, end):
        base = float(bars[index - lookback]["close"])
        current = float(bars[index]["close"])
        future = float(bars[index + horizon]["close"])
        if base <= 0 or current <= 0:
            continue
        factors.append(current / base - 1.0)
        forwards.append(future / current - 1.0)
    return _pearson(factors, forwards)


class FactorAgent(MonitorAgent):
    key = "factor"
    label = "因子"
    dimension = "factor"
    description = "动量/反转/波动/量能因子合成，附历史样本内 IC 自检"
    weight = 0.14
    min_bars = 12

    def evaluate(self, ctx: AgentContext) -> Mapping[str, Any]:
        bars = ctx.bars
        momentum_5 = momentum_pct(bars, 5)
        momentum_10 = momentum_pct(bars, 10)
        momentum_20 = momentum_pct(bars, 20)
        reversal_5 = -momentum_5

        returns = [
            pct_change(float(bars[index]["close"]), float(bars[index - 1]["close"]))
            for index in range(max(1, len(bars) - 20), len(bars))
        ]
        volatility_20 = _std(returns)
        volumes = [float(bar.get("volume") or 0.0) for bar in bars[-20:]]
        volume_z = _zscore(volumes)

        # 合成因子：中期动量为主，短期反转与量能做修正；统一 z 化后映射 0-100。
        composite = (
            momentum_10 * 0.4
            + momentum_20 * 0.3
            + reversal_5 * 0.15
            + (volume_z or 0.0) * 1.2
        )
        score = clamp(50.0 + composite * 5.0, 0.0, 100.0)

        ic_5d = _momentum_ic(bars, horizon=5, lookback=5)
        ic_sample = max(0, len(bars) - 5 - 5)
        # IC 绝对值越大、样本越长，因子解释力越可信；IC 接近 0 时置信度不高于中性。
        confidence = clamp(0.35 + (abs(ic_5d) if ic_5d is not None else 0.0) * 0.5
                           + min(0.1, ic_sample / 600.0), 0.2, 0.9)
        return {
            "score": score,
            "bias": bias_from_score(score),
            "confidence": confidence,
            "features": {
                "momentum_5d_pct": momentum_5,
                "momentum_10d_pct": momentum_10,
                "momentum_20d_pct": momentum_20,
                "reversal_5d_pct": reversal_5,
                "volatility_20d_pct": volatility_20,
                "volume_zscore_20d": volume_z,
                "composite_factor": composite,
                "momentum_ic_5d": ic_5d,
                "ic_sample_size": ic_sample,
            },
            "notes": [
                f"合成因子 {composite:+.2f}，历史动量 IC "
                f"{'暂无' if ic_5d is None else f'{ic_5d:+.3f}'}",
            ],
        }
