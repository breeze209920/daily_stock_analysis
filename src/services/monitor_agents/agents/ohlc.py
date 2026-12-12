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

from typing import Any, Dict, Mapping

from src.services.monitor_agents.agents.consensus import (
    CONSENSUS_MAX_TILT_PCT,
    build_reasoning_payload,
)
from src.services.monitor_agents.base import (
    BIAS_NEUTRAL,
    AgentContext,
    MonitorAgent,
    bias_from_score,
    clamp,
)
from src.services.ohlc_forecast import build_ohlc_forecast, price_limit_pct_for


# 收盘价漂移中「推理倾向」通道的占比；与 ohlc_forecast.raw_drift 的 0.65 系数一致。
_DRIFT_TILT_SHARE = 0.65
# Kronos 模型参考在收盘漂移中的混合权重：集成为主、模型校准为辅。
KRONOS_REFERENCE_WEIGHT = 0.25
# 台账锚点与最新收盘允许的最大偏差：超过即视为过期预测，不参与混合。
_ANCHOR_TOLERANCE = 0.005


def _kronos_reference(ctx: AgentContext) -> Dict[str, Any]:
    """校验 Kronos 台账参考的时效与锚点，返回可供 ``build_ohlc_forecast`` 混合的参数。

    只有「目标日晚于最新 K 线」且「锚点收盘与最新收盘一致」的预测才参与混合；
    盘中已实现的预测、跨日陈旧预测一律跳过，避免把昨天的结论混进明天的四价。
    """
    reference = ctx.extras.get("kronos_reference") or {}
    base: Dict[str, Any] = {"applied": False, "weight": KRONOS_REFERENCE_WEIGHT}
    if not reference:
        return {**base, "reason": "无 Kronos 台账留存"}
    target_day = str(reference.get("target_date") or "")[:10]
    prev_close = reference.get("prev_close")
    close = reference.get("close")
    last_close = ctx.bars[-1].get("close") if ctx.bars else None
    if not target_day or not ctx.as_of or target_day <= ctx.as_of:
        return {**base, "reason": "目标日不晚于最新 K 线，视为已过期", "target_date": target_day or None}
    try:
        anchor = float(prev_close)
        model_close = float(close)
        latest = float(last_close)
    except (TypeError, ValueError):
        return {**base, "reason": "台账四价字段不完整", "target_date": target_day}
    if anchor <= 0 or model_close <= 0 or latest <= 0:
        return {**base, "reason": "台账四价字段无效", "target_date": target_day}
    if abs(anchor - latest) / latest > _ANCHOR_TOLERANCE:
        return {
            **base,
            "reason": "锚点与最新收盘不一致，跳过混合",
            "target_date": target_day,
            "anchor_close": anchor,
            "latest_close": latest,
        }
    change_pct = (model_close / anchor - 1.0) * 100.0
    return {
        "applied": True,
        "weight": KRONOS_REFERENCE_WEIGHT,
        "target_date": target_day,
        "as_of_date": reference.get("as_of_date"),
        "source": reference.get("source"),
        "predicted_close": model_close,
        "change_pct": round(change_pct, 4),
    }


def _vote_contributions(consensus: Any, damping: float) -> list:
    """把共识逐票折算成对四价收盘漂移的定量贡献（单位 %）。

    链路：单元分 → 加权票（权重×置信度归一化）→ 共识分 → 倾向（±2.4% 封顶）
    → 收盘漂移（倾向通道占 0.65）。动作 / 周线倾斜不归属单一方向单元，
    因此这里只拆「评分倾向」部分；求和即全体方向单元对漂移的合计贡献。
    """
    payload = consensus.payload or {}
    votes = payload.get("votes") or []
    weight_total = sum(float(vote.get("effective_weight") or 0.0) for vote in votes)
    contributions = []
    for vote in votes:
        effective = float(vote.get("effective_weight") or 0.0)
        score_contribution = float(vote.get("contribution") or 0.0)
        tilt_pct = score_contribution * damping / 50.0 * CONSENSUS_MAX_TILT_PCT
        contributions.append({
            "key": vote.get("key"),
            "label": vote.get("label"),
            "score": vote.get("score"),
            "bias": vote.get("bias"),
            "weight_share": round(effective / weight_total, 4) if weight_total > 0 else 0.0,
            "score_contribution": round(score_contribution * damping, 4),
            "tilt_pct": round(tilt_pct, 4),
            "drift_pct": round(tilt_pct * _DRIFT_TILT_SHARE, 4),
        })
    return contributions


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

        kronos = _kronos_reference(ctx)
        forecast = build_ohlc_forecast(
            ctx.bars,
            reasoning,
            code=ctx.code,
            price_limit_pct=price_limit_pct_for(ctx.code),
            market_bars=ctx.market_bars if ctx.market_code and ctx.market_code != ctx.code else None,
            market_code=ctx.market_code,
            reference_change_pct=kronos.get("change_pct") if kronos.get("applied") else None,
            reference_weight=float(kronos.get("weight") or 0.0) if kronos.get("applied") else 0.0,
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
            "contributions": _vote_contributions(consensus, damping),
            "kronos_reference": kronos,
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
                *([f"Kronos 参考 {kronos['change_pct']:+.2f}%（权重 {kronos['weight']:.0%}）"] if kronos.get("applied") else []),
            ],
            "payload": payload,
        }
