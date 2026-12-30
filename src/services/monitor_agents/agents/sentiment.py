# -*- coding: utf-8 -*-
"""情绪 Agent：涨跌延续性、参与度与波动温度。

情绪口径只用日线可验证的行为特征：连涨/连跌、上涨天数占比、振幅变化与
接近涨跌停的极端交易日占比，不引入无法留痕的主观打分。
"""

from __future__ import annotations

from typing import Any, List, Mapping

from src.services.monitor_agents.base import (
    AgentContext,
    MonitorAgent,
    atr_pct,
    bias_from_score,
    clamp,
    pct_change,
)
from src.services.ohlc_forecast import price_limit_pct_for


def _streak(bars: List[Mapping[str, float]]) -> int:
    """连续同向天数：正数为连涨，负数为连跌。"""
    streak = 0
    for index in range(len(bars) - 1, 0, -1):
        change = float(bars[index]["close"]) - float(bars[index - 1]["close"])
        if change == 0:
            break
        direction = 1 if change > 0 else -1
        if streak == 0:
            streak = direction
        elif (streak > 0) != (direction > 0):
            break
        else:
            streak += direction
    return streak


class SentimentAgent(MonitorAgent):
    key = "sentiment"
    label = "情绪"
    dimension = "sentiment"
    description = "涨跌延续性、上涨天数占比、振幅温度与极端交易日占比"
    weight = 0.12
    min_bars = 6

    def evaluate(self, ctx: AgentContext) -> Mapping[str, Any]:
        bars = ctx.bars
        sample = bars[-10:]
        changes = [
            pct_change(float(sample[index]["close"]), float(sample[index - 1]["close"]))
            for index in range(1, len(sample))
        ]
        up_days = sum(1 for change in changes if change > 0)
        up_ratio = up_days / len(changes) if changes else 0.5
        streak = _streak(bars[-10:])
        current_atr = atr_pct(bars)
        long_atr = atr_pct(bars, window=20)
        volatility_heat = current_atr / long_atr if long_atr > 0 else 1.0
        limit_pct = price_limit_pct_for(ctx.code, name=ctx.name, as_of=ctx.as_of or None)
        extreme_days = (
            sum(1 for change in changes if abs(change) >= limit_pct * 0.8)
            if limit_pct is not None else 0
        )
        extreme_ratio = extreme_days / len(changes) if changes else 0.0

        score = clamp(
            50.0
            + (up_ratio - 0.5) * 80.0
            + clamp(streak, -3, 3) * 4.0
            + (volatility_heat - 1.0) * 8.0
            - extreme_ratio * 20.0,
            0.0,
            100.0,
        )
        temperature = "过热" if score >= 76 else ("偏冷" if score <= 28 else "中性")
        confidence = clamp(0.4 + abs(up_ratio - 0.5) * 0.6 + min(0.1, abs(streak) * 0.03), 0.2, 0.86)
        return {
            "score": score,
            "bias": bias_from_score(score),
            "confidence": confidence,
            "features": {
                "up_day_ratio_10d": up_ratio,
                "streak_days": streak,
                "atr_pct": current_atr,
                "atr20_pct": long_atr,
                "volatility_heat": volatility_heat,
                "extreme_day_ratio": extreme_ratio,
                "limit_pct": limit_pct,
                "temperature": temperature,
            },
            "notes": [f"情绪温度 {temperature}，上涨天数占比 {up_ratio * 100:.0f}%"],
        }
