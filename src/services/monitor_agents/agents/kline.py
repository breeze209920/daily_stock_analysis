# -*- coding: utf-8 -*-
"""K 线 Agent：均线结构、趋势形态与关键价位。

输出直接服务 OHLC 优化的两个输入：
- ``weekly_trend``：给 ``build_ohlc_forecast`` 提供周线趋势倾向；
- ``support/resistance``：给校验器判断四价是否越过关键价位。
"""

from __future__ import annotations

from typing import Any, Mapping

from src.services.monitor_agents.base import (
    AgentContext,
    MonitorAgent,
    atr_pct,
    bias_from_score,
    clamp,
    moving_average,
    pct_change,
)


def _weekly_trend(bars) -> str:
    """用近 5 个交易日近似周线趋势（不足则按可用区间）。"""
    if len(bars) < 4:
        return "flat"
    change = pct_change(float(bars[-1]["close"]), float(bars[-4]["close"]))
    if change > 1.0:
        return "up"
    if change < -1.0:
        return "down"
    return "flat"


class KlineAgent(MonitorAgent):
    key = "kline"
    label = "K线"
    dimension = "kline"
    description = "MA5/10/20 结构、趋势形态、关键支撑压力与周线倾向"
    weight = 0.14
    min_bars = 10

    def evaluate(self, ctx: AgentContext) -> Mapping[str, Any]:
        bars = ctx.bars
        close_list = [float(bar["close"]) for bar in bars]
        last_close = close_list[-1]
        ma5 = moving_average(close_list, 5)
        ma10 = moving_average(close_list, 10)
        ma20 = moving_average(close_list, 20)
        alignment = 0
        if ma5 is not None and ma10 is not None and ma20 is not None:
            alignment = 1 if ma5 >= ma10 >= ma20 else (-1 if ma5 <= ma10 <= ma20 else 0)
        above_ma20 = ma20 is not None and last_close >= ma20

        window = bars[-20:] if len(bars) >= 20 else bars
        recent_high = max(float(bar["high"]) for bar in window)
        recent_low = min(float(bar["low"]) for bar in window)

        last_bar = bars[-1]
        body = abs(float(last_bar["close"]) - float(last_bar["open"]))
        full_range = max(1e-9, float(last_bar["high"]) - float(last_bar["low"]))
        body_ratio = body / full_range
        gap_pct = 0.0
        if len(bars) >= 2:
            gap_pct = pct_change(float(last_bar["open"]), float(bars[-2]["close"]))
        current_atr = atr_pct(bars)
        weekly = _weekly_trend(bars)

        score = clamp(
            50.0
            + alignment * 8.0
            + (6.0 if above_ma20 else -6.0)
            + (weekly == "up" and 5.0 or weekly == "down" and -5.0 or 0.0)
            + (body_ratio - 0.5) * 8.0,
            0.0,
            100.0,
        )
        confidence = clamp(0.45 + (0.12 if alignment != 0 else 0.0) + min(0.12, current_atr / 40.0), 0.2, 0.88)
        return {
            "score": score,
            "bias": bias_from_score(score),
            "confidence": confidence,
            "features": {
                "ma5": ma5,
                "ma10": ma10,
                "ma20": ma20,
                "ma_alignment": alignment,
                "above_ma20": above_ma20,
                "support_20d": recent_low,
                "resistance_20d": recent_high,
                "distance_to_support_pct": pct_change(last_close, recent_low),
                "distance_to_resistance_pct": pct_change(last_close, recent_high),
                "gap_pct": gap_pct,
                "body_ratio": body_ratio,
                "atr_pct": current_atr,
                "weekly_trend": weekly,
            },
            "notes": [
                f"均线{'多头' if alignment > 0 else ('空头' if alignment < 0 else '交织')}排列，"
                f"周线倾向 {weekly}",
            ],
        }
