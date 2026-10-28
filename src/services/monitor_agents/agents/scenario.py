# -*- coding: utf-8 -*-
"""情景 Agent：乐观 / 基准 / 悲观三情景的价格区间与概率。

概率由动量、波动与均线位置共同决定，三情景概率之和恒为 1；
价格目标使用 ATR 缩放，避免在低波动或极端波动时给出不合常理的区间。
"""

from __future__ import annotations

from typing import Any, Mapping

from src.services.monitor_agents.base import (
    AgentContext,
    MonitorAgent,
    atr_pct,
    bias_from_score,
    clamp,
    momentum_pct,
    moving_average,
)


class ScenarioAgent(MonitorAgent):
    key = "scenario"
    label = "情景"
    dimension = "scenario"
    description = "乐观/基准/悲观情景价格目标与概率分布"
    weight = 0.12
    min_bars = 10

    def evaluate(self, ctx: AgentContext) -> Mapping[str, Any]:
        bars = ctx.bars
        last_close = float(bars[-1]["close"])
        current_atr = atr_pct(bars)
        momentum = momentum_pct(bars, 5)
        ma10 = moving_average([bar["close"] for bar in bars], 10)
        ma20 = moving_average([bar["close"] for bar in bars], 20)
        trend_bonus = 0.0
        if ma10 is not None and ma20 is not None:
            trend_bonus = 1.0 if ma10 >= ma20 else -1.0
        above_ma20 = ma20 is not None and last_close >= ma20

        # 基准漂移：5 日动量衰减后叠加均线结构，限制在 0.5×ATR 以内。
        raw_drift_pct = clamp(momentum * 0.35 + trend_bonus * 0.15, -current_atr * 0.5, current_atr * 0.5)
        base_close = last_close * (1 + raw_drift_pct / 100.0)
        bull_close = base_close * (1 + current_atr * 0.9 / 100.0)
        bear_close = base_close * (1 - current_atr * 0.9 / 100.0)

        # 概率：动量与均线位置共同决定风险偏好，再归一化。
        tilt = clamp(momentum / 8.0 + (0.15 if above_ma20 else -0.15) + trend_bonus * 0.05, -1.0, 1.0)
        bull_prob = clamp(0.33 + tilt * 0.22, 0.08, 0.72)
        bear_prob = clamp(0.33 - tilt * 0.22, 0.08, 0.72)
        base_prob = max(0.05, 1.0 - bull_prob - bear_prob)
        total = bull_prob + base_prob + bear_prob
        bull_prob /= total
        base_prob /= total
        bear_prob /= total

        expected_move_pct = (bull_prob - bear_prob) * current_atr * 0.9
        score = clamp(50.0 + expected_move_pct * 12.0, 0.0, 100.0)
        confidence = clamp(0.4 + abs(expected_move_pct) * 0.05, 0.2, 0.85)
        return {
            "score": score,
            "bias": bias_from_score(score),
            "confidence": confidence,
            "features": {
                "bull_close": bull_close,
                "base_close": base_close,
                "bear_close": bear_close,
                "bull_prob": bull_prob,
                "base_prob": base_prob,
                "bear_prob": bear_prob,
                "expected_move_pct": expected_move_pct,
                "atr_pct": current_atr,
                "trend_alignment": trend_bonus,
            },
            "notes": [
                f"情景概率 乐观 {bull_prob * 100:.0f}% / 基准 {base_prob * 100:.0f}% / 悲观 {bear_prob * 100:.0f}%",
            ],
        }
