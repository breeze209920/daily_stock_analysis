# -*- coding: utf-8 -*-
"""校验 Agent：四价物理自洽、关键价位与置信度质量门。

校验器不参与方向投票（``directional=False``），只输出质量结论：
- ``pass``：四价合法且未越过关键价位；
- ``warn``：四价合法但存在需人工关注的偏离（如越过 20 日区间、置信度偏低）；
- ``reject``：四价违反物理约束或涨跌停约束，必须阻止大屏展示为「有效预测」。
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from src.services.monitor_agents.base import (
    BIAS_NEUTRAL,
    AgentContext,
    MonitorAgent,
    clamp,
)
from src.services.ohlc_forecast import price_limit_pct_for, validate_ohlc

# 越过 20 日关键价位超过该阈值（%）才提示，避免贴着支撑/压力的正常波动被误报。
_LEVEL_WARN_PCT = 1.5
# 置信度低于该值视为「低置信」，只提示不阻断。
_LOW_CONFIDENCE = 0.35


def _level_warnings(forecast: Mapping[str, Any], kline: Optional[Any]) -> List[str]:
    warnings: List[str] = []
    if kline is None or not getattr(kline, "ok", False):
        return warnings
    features = kline.features or {}
    resistance = features.get("resistance_20d")
    support = features.get("support_20d")
    high = forecast.get("high")
    low = forecast.get("low")
    if isinstance(resistance, (int, float)) and resistance > 0 and isinstance(high, (int, float)):
        if (high / resistance - 1) * 100 > _LEVEL_WARN_PCT:
            warnings.append(f"预测最高价越过 20 日压力位 {resistance:.2f}")
    if isinstance(support, (int, float)) and support > 0 and isinstance(low, (int, float)):
        if (1 - low / support) * 100 > _LEVEL_WARN_PCT:
            warnings.append(f"预测最低价跌破 20 日支撑位 {support:.2f}")
    return warnings


class ValidatorAgent(MonitorAgent):
    key = "validator"
    label = "校验"
    dimension = "validator"
    description = "四价物理约束、涨跌停区间、关键价位与置信度质量门"
    weight = 0.0
    directional = False
    min_bars = 2

    def available(self, ctx: AgentContext) -> bool:
        return len(ctx.bars) >= 1

    def evaluate(self, ctx: AgentContext) -> Mapping[str, Any]:
        ohlc = ctx.upstream.get("ohlc")
        checks: Dict[str, Any] = {
            "bars": len(ctx.bars),
            "limit_pct": price_limit_pct_for(ctx.code, name=ctx.name, as_of=ctx.as_of or None),
        }
        issues: List[str] = []
        warnings: List[str] = []

        if ohlc is None or not ohlc.ok or not ohlc.payload:
            # 没有可校验的四价时，退化为输入数据体检，保持本单元独立可运行。
            checks["forecast_present"] = False
            bars = ctx.bars
            if len(bars) < 2:
                issues.append("日线不足 2 根")
            if bars and float(bars[-1]["close"]) <= 0:
                issues.append("最新收盘价非正")
            for prompt_index, bar in enumerate(bars[-5:]):
                if float(bar["high"]) < float(bar["low"]):
                    issues.append(f"倒数第 {prompt_index + 1} 根最高价低于最低价")
            verdict = "reject" if issues else "pass"
            return {
                "score": None,
                "bias": BIAS_NEUTRAL,
                "confidence": 0.0,
                "features": {"verdict": verdict, "forecast_present": False, **checks},
                "notes": ["无四价可校验，已改为输入数据体检"],
                "payload": {"verdict": verdict, "issues": issues, "warnings": warnings, "checks": checks},
            }

        forecast = ohlc.payload
        checks["forecast_present"] = True
        if "limit_pct" in forecast:
            raw_limit_pct = forecast.get("limit_pct")
            limit_pct = float(raw_limit_pct) if raw_limit_pct is not None else None
        else:
            limit_pct = price_limit_pct_for(
                ctx.code,
                name=ctx.name,
                as_of=forecast.get("limit_as_of") or None,
            )
        checks["limit_pct"] = limit_pct
        issues.extend(validate_ohlc({**forecast, "prev_close": forecast.get("prev_close")}, price_limit_pct=limit_pct))
        warnings.extend(_level_warnings(forecast, ctx.upstream.get("kline")))

        confidence = (forecast.get("confidence") or {}).get("score")
        if isinstance(confidence, (int, float)) and confidence < _LOW_CONFIDENCE:
            warnings.append(f"预测置信度偏低（{confidence:.2f}）")
        checks["confidence"] = confidence
        checks["valid_flag"] = forecast.get("valid")

        if issues:
            verdict = "reject"
        elif warnings:
            verdict = "warn"
        else:
            verdict = "pass"
        confidence_out = clamp(1.0 if verdict == "pass" else (0.6 if verdict == "warn" else 0.2), 0.0, 1.0)
        return {
            "score": None,
            "bias": BIAS_NEUTRAL,
            "confidence": confidence_out,
            "features": {"verdict": verdict, **checks, "issue_count": len(issues)},
            "notes": [
                f"质量门 {verdict}" + (f"，问题 {len(issues)} 项" if issues else "")
                + (f"，提示 {len(warnings)} 项" if warnings else ""),
            ],
            "payload": {"verdict": verdict, "issues": issues, "warnings": warnings, "checks": checks},
        }
