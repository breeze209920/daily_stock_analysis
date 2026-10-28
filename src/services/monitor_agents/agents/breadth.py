# -*- coding: utf-8 -*-
"""盘面 Agent：K 线内部结构、承接位置与突破状态。

与 K 线 Agent 的分工：
- 盘面关注「当日买卖力量落在什么位置」（收盘位置 CLV、上下影线、跳空回补、区间突破）；
- K 线关注「多周期均线结构与趋势形态」。
两者不做重复计算，避免同一特征被多次投票放大。
"""

from __future__ import annotations

from typing import Any, Mapping

from src.services.monitor_agents.base import (
    AgentContext,
    MonitorAgent,
    bias_from_score,
    clamp,
)


def _close_location_value(bar: Mapping[str, float]) -> float:
    """收盘位置（0=最低，1=最高），衡量当日承接力度。"""
    high = float(bar["high"])
    low = float(bar["low"])
    if high - low <= 1e-9:
        return 0.5
    return clamp((float(bar["close"]) - low) / (high - low), 0.0, 1.0)


def _wick_imbalance(bar: Mapping[str, float]) -> float:
    """影线失衡：(下影 − 上影) / 总振幅，正值代表下方承接更强。"""
    high = float(bar["high"])
    low = float(bar["low"])
    body_high = max(float(bar["open"]), float(bar["close"]))
    body_low = min(float(bar["open"]), float(bar["close"]))
    total = high - low
    if total <= 1e-9:
        return 0.0
    return clamp(((body_low - low) - (high - body_high)) / total, -1.0, 1.0)


class BreadthAgent(MonitorAgent):
    key = "breadth"
    label = "盘面"
    dimension = "breadth"
    description = "收盘承接位置、影线失衡、跳空回补与 20 日区间突破"
    weight = 0.11
    min_bars = 6

    def evaluate(self, ctx: AgentContext) -> Mapping[str, Any]:
        bars = ctx.bars
        recent = bars[-5:]
        clv = sum(_close_location_value(bar) for bar in recent) / len(recent)
        wick = sum(_wick_imbalance(bar) for bar in recent) / len(recent)

        window = bars[-20:] if len(bars) >= 20 else bars
        prior = window[:-1] if len(window) > 1 else window
        prior_high = max(float(bar["high"]) for bar in prior)
        prior_low = min(float(bar["low"]) for bar in prior)
        last_close = float(bars[-1]["close"])
        breakout = 0.0
        if last_close > prior_high:
            breakout = 1.0
        elif last_close < prior_low:
            breakout = -1.0

        gap_count = 0
        for index in range(max(1, len(bars) - 5), len(bars)):
            previous_high = float(bars[index - 1]["high"])
            previous_low = float(bars[index - 1]["low"])
            if float(bars[index]["low"]) > previous_high or float(bars[index]["high"]) < previous_low:
                gap_count += 1

        score = clamp(
            50.0
            + (clv - 0.5) * 70.0
            + wick * 18.0
            + breakout * 8.0,
            0.0,
            100.0,
        )
        confidence = clamp(0.38 + abs(clv - 0.5) * 0.6 + abs(wick) * 0.2, 0.2, 0.85)
        return {
            "score": score,
            "bias": bias_from_score(score),
            "confidence": confidence,
            "features": {
                "close_location_value_5d": clv,
                "wick_imbalance_5d": wick,
                "range_high_20d": prior_high,
                "range_low_20d": prior_low,
                "breakout_state": "向上突破" if breakout > 0 else ("向下跌破" if breakout < 0 else "区间内"),
                "gap_count_5d": gap_count,
                "last_close": last_close,
            },
            "notes": [f"近 5 日收盘承接位置 {clv * 100:.0f}%，区间状态：{('向上突破' if breakout > 0 else ('向下跌破' if breakout < 0 else '区间内'))}"],
        }
