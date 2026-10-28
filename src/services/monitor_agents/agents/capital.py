# -*- coding: utf-8 -*-
"""资金 Agent：量能强弱、资金流向代理与筹码承接力度。

本单元不依赖外部资金接口，全部指标由日线量价推导，口径固定、可回归：
- 量比（5 日均量 / 20 日均量）刻画放量/缩量；
- 有符号成交额（涨日量能 − 跌日量能）刻画资金净流向代理；
- OBV 斜率刻画资金累积/派发方向。
"""

from __future__ import annotations

from typing import Any, List, Mapping

from src.services.monitor_agents.base import (
    AgentContext,
    MonitorAgent,
    bias_from_score,
    clamp,
    moving_average,
)


def _obv_slope_pct(bars: List[Mapping[str, float]], window: int = 10) -> float:
    """OBV 近 N 日斜率（相对日均量归一，%）。"""
    if len(bars) < 3:
        return 0.0
    obv = 0.0
    series: List[float] = [0.0]
    for index in range(1, len(bars)):
        volume = float(bars[index].get("volume") or 0.0)
        if float(bars[index]["close"]) >= float(bars[index - 1]["close"]):
            obv += volume
        else:
            obv -= volume
        series.append(obv)
    sample = series[-max(2, window):]
    average_volume = moving_average([float(bar.get("volume") or 0.0) for bar in bars], window)
    if not average_volume:
        return 0.0
    slope = (sample[-1] - sample[0]) / max(1, len(sample) - 1)
    return clamp(slope / average_volume * 100.0, -100.0, 100.0)


def _signed_flow_ratio(bars: List[Mapping[str, float]], window: int = 10) -> float:
    """有符号成交额占比：+1 全部流入，-1 全部流出。"""
    sample = bars[-window:]
    inflow = 0.0
    outflow = 0.0
    for index, bar in enumerate(sample):
        if index == 0:
            continue
        amount = max(0.0, float(bar.get("volume") or 0.0)) * float(bar["close"])
        if float(bar["close"]) >= float(sample[index - 1]["close"]):
            inflow += amount
        else:
            outflow += amount
    total = inflow + outflow
    if total <= 0:
        return 0.0
    return clamp((inflow - outflow) / total, -1.0, 1.0)


class CapitalAgent(MonitorAgent):
    key = "capital"
    label = "资金"
    dimension = "capital"
    description = "量比、资金净流向代理、OBV 累积/派发与放量一致性"
    weight = 0.13
    min_bars = 5

    def evaluate(self, ctx: AgentContext) -> Mapping[str, Any]:
        bars = ctx.bars
        volumes = [float(bar.get("volume") or 0.0) for bar in bars]
        vol_ma5 = moving_average(volumes, 5)
        vol_ma20 = moving_average(volumes, 20)
        volume_ratio = (vol_ma5 / vol_ma20) if vol_ma5 and vol_ma20 else None
        flow_ratio = _signed_flow_ratio(bars)
        obv_slope = _obv_slope_pct(bars)
        latest_volume_ratio = (
            volumes[-1] / vol_ma20 if vol_ma20 and volumes[-1] > 0 else None
        )

        # 资金方向以有符号成交额为主，OBV 斜率与量比做强度和一致性修正。
        score = clamp(
            50.0
            + flow_ratio * 34.0
            + clamp(obv_slope / 3.0, -10.0, 10.0)
            + (4.0 if volume_ratio and volume_ratio > 1.15 and flow_ratio > 0 else 0.0)
            - (4.0 if volume_ratio and volume_ratio > 1.15 and flow_ratio < 0 else 0.0),
            0.0,
            100.0,
        )
        confidence = clamp(0.42 + abs(flow_ratio) * 0.4 + min(0.12, abs(obv_slope) / 100.0), 0.2, 0.88)
        return {
            "score": score,
            "bias": bias_from_score(score),
            "confidence": confidence,
            "features": {
                "volume_ma5": vol_ma5,
                "volume_ma20": vol_ma20,
                "volume_ratio_5_20": volume_ratio,
                "latest_volume_ratio": latest_volume_ratio,
                "signed_flow_ratio": flow_ratio,
                "obv_slope_pct": obv_slope,
                "amount_proxy": round(
                    sum(float(bar.get("volume") or 0.0) * float(bar["close"]) for bar in bars[-5:]),
                    0,
                ),
            },
            "notes": [
                "资金流向为量价代理口径，未接入逐笔/北向明细",
                f"近 10 日净流向占比 {flow_ratio * 100:+.1f}%",
            ],
        }
