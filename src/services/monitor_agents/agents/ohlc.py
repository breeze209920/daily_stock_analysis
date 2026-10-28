# -*- coding: utf-8 -*-
"""OHLC 优化 Agent：把共识结论注入四价预测核心链路。

这是 10 个单元里唯一直接产出四价的单元。它不重复取数，而是消费
``consensus``（已汇总大盘/资金/情绪/盘面/因子/情景/K线）与 ``kline`` 的周线倾向，
再调用仓库既有的 ``build_ohlc_forecast`` 完成：
推理倾向 → ATR 振幅 → 大盘锚定 → 涨跌停裁剪 → 四价物理自洽 → 置信度定级。

可选的 ``ctx.extras["calibration"]`` 提供台账回测阻尼：历史偏差越大，
推理倾向越向中性收敛，降低连续同向误判造成的精度抖动。
"""

from __future__ import annotations

from typing import Any, Mapping

from src.services.monitor_agents.agents.consensus import build_reasoning_payload
from src.services.monitor_agents.base import (
    BIAS_NEUTRAL,
    AgentContext,
    MonitorAgent,
    bias_from_score,
    clamp,
)
from src.services.ohlc_forecast import build_ohlc_forecast, price_limit_pct_for


class OhlcAgent(MonitorAgent):
    key = "ohlc"
    label = "OHLC"
    dimension = "ohlc"
    description = "共识注入 → 四价预测 → 涨跌停/物理自洽 → 精度反馈阻尼"
    weight = 0.0
    min_bars = 2

    def available(self, ctx: AgentContext) -> bool:
        consensus = ctx.upstream.get("consensus")
        return len(ctx.bars) >= 2 and consensus is not None and consensus.ok

    def evaluate(self, ctx: AgentContext) -> Mapping[str, Any]:
        consensus = ctx.upstream["consensus"]
        reasoning = build_reasoning_payload(consensus, ctx)
        calibration = ctx.extras.get("calibration") or {}
        damping = clamp(float(calibration.get("damping") or 1.0), 0.5, 1.0)
        # 阻尼只作用于「相对 50 的偏移」，不让历史偏差把方向反转。
        damped_score = clamp(50.0 + (float(reasoning["score"]) - 50.0) * damping, 0.0, 100.0)
        reasoning["score"] = round(damped_score, 3)

        forecast = build_ohlc_forecast(
            ctx.bars,
            reasoning,
            code=ctx.code,
            price_limit_pct=price_limit_pct_for(ctx.code),
            market_bars=ctx.market_bars if ctx.market_code and ctx.market_code != ctx.code else None,
            market_code=ctx.market_code,
        )
        if not forecast.get("available"):
            return {
                "score": None,
                "bias": BIAS_NEUTRAL,
                "confidence": 0.0,
                "features": {"available": False, "reason": forecast.get("reason")},
                "notes": [str(forecast.get("reason") or "四价预测不可用")],
            }

        confidence = (forecast.get("confidence") or {}).get("score", 0.0)
        score = clamp(50.0 + float(forecast.get("change_pct") or 0.0) * 12.0, 0.0, 100.0)
        optimizer = {
            "method": forecast.get("method"),
            "consensus_score": consensus.score,
            "consensus_bias": consensus.bias,
            "tilt_damping": round(damping, 4),
            "calibration": calibration or None,
            "reasoning_action": reasoning.get("action"),
            "weekly_trend": reasoning.get("weekly_trend"),
        }
        payload = dict(forecast)
        payload["optimizer"] = optimizer
        return {
            "score": score,
            "bias": bias_from_score(score),
            "confidence": clamp(float(confidence), 0.0, 1.0),
            "features": {
                "available": True,
                "prev_close": forecast.get("prev_close"),
                "open": forecast.get("open"),
                "high": forecast.get("high"),
                "low": forecast.get("low"),
                "close": forecast.get("close"),
                "change_pct": forecast.get("change_pct"),
                "range_pct": forecast.get("range_pct"),
                "valid": forecast.get("valid"),
            },
            "notes": [
                f"四价 {forecast.get('open')}/{forecast.get('high')}/{forecast.get('low')}/{forecast.get('close')}，"
                f"置信度 {confidence:.2f}",
            ],
            "payload": payload,
        }
