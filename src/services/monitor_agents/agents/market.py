# -*- coding: utf-8 -*-
"""大盘 Agent：指数趋势、均线位置与个股相对强弱。"""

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
    pct_change,
    score_from_delta,
)


class MarketAgent(MonitorAgent):
    key = "market"
    label = "大盘"
    dimension = "market"
    description = "指数趋势、均线结构、波动水位与个股相对强弱"
    weight = 0.14
    min_bars = 2

    def evaluate(self, ctx: AgentContext) -> Mapping[str, Any]:
        # 指数自身既是大盘基准，也是被预测标的；此时 market_bars 与 bars 同源。
        index_bars = ctx.market_bars or ctx.bars
        target_bars = ctx.bars
        index_mom5 = momentum_pct(index_bars, 5)
        index_mom20 = momentum_pct(index_bars, 20)
        index_atr = atr_pct(index_bars)
        index_ma20 = moving_average([bar["close"] for bar in index_bars], 20)
        last_index_close = index_bars[-1]["close"]
        above_ma20 = index_ma20 is not None and last_index_close >= index_ma20

        target_mom5 = momentum_pct(target_bars, 5)
        relative_strength = clamp(target_mom5 - index_mom5, -12.0, 12.0)

        # 指数动量占主要权重，均线位置与个股相对强弱做修正，避免只看单日涨跌。
        base = score_from_delta(index_mom5, scale=3.0)
        score = clamp(
            base
            + (6.0 if above_ma20 else -6.0)
            + clamp(relative_strength, -6.0, 6.0),
            0.0,
            100.0,
        )
        regime = "上行" if index_mom20 > 1.5 and above_ma20 else (
            "下行" if index_mom20 < -1.5 and not above_ma20 else "震荡"
        )
        confidence = clamp(
            0.45 + min(0.3, abs(index_mom5) / 10.0) + (0.1 if index_ma20 is not None else 0.0),
            0.2,
            0.9,
        )
        return {
            "score": score,
            "bias": bias_from_score(score),
            "confidence": confidence,
            "features": {
                "market_code": ctx.market_code or ctx.code,
                "index_close": last_index_close,
                "index_change_pct": pct_change(last_index_close, index_bars[-2]["close"])
                if len(index_bars) >= 2 else 0.0,
                "index_momentum_5d_pct": index_mom5,
                "index_momentum_20d_pct": index_mom20,
                "index_atr_pct": index_atr,
                "index_ma20": index_ma20,
                "index_above_ma20": above_ma20,
                "relative_strength_5d_pct": relative_strength,
                "regime": regime,
            },
            "notes": [f"指数{regime}，个股相对强弱 {relative_strength:+.2f}%"],
        }
