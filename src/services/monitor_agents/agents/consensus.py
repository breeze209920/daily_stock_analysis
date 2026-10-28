# -*- coding: utf-8 -*-
"""共识 Agent：把各维度 Agent 的方向性输出裁决为统一票权。

规则：
- 只在 ``status=ok`` 的方向性单元之间投票，权重按「声明权重 × 置信度」归一化；
- 任一单元被停用 / 数据不足时自动重新归一化，不把缺失当成看空；
- 输出 ``score`` / ``bias`` / ``confidence`` / ``agreement`` 与逐票贡献，
  供 OHLC 优化链路注入 ``build_ohlc_forecast`` 的推理倾向。
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping

from src.services.monitor_agents.base import (
    BIAS_BEARISH,
    BIAS_BULLISH,
    AgentContext,
    AgentOutput,
    MonitorAgent,
    bias_from_score,
    clamp,
)

# 与 ``ohlc_forecast`` 的推理倾向上限保持一致，避免共识分数把四价推到极端。
CONSENSUS_MAX_TILT_PCT = 2.4
# 参与方向投票的单元；校验器属于质量门，不参与方向裁决。
DIRECTIONAL_KEYS = ("market", "capital", "sentiment", "breadth", "factor", "scenario", "kline")


class ConsensusAgent(MonitorAgent):
    key = "consensus"
    label = "共识"
    dimension = "consensus"
    description = "多维度加权投票、分歧度与方向裁决"
    weight = 0.0
    min_bars = 0

    def available(self, ctx: AgentContext) -> bool:
        return any(
            ctx.upstream.get(key) is not None and ctx.upstream[key].ok
            for key in DIRECTIONAL_KEYS
        )

    def evaluate(self, ctx: AgentContext) -> Mapping[str, Any]:
        votes: List[Dict[str, Any]] = []
        weighted_sum = 0.0
        weight_total = 0.0
        confidence_weighted = 0.0
        bullish_weight = 0.0
        bearish_weight = 0.0

        for key in DIRECTIONAL_KEYS:
            output = ctx.upstream.get(key)
            if output is None or not output.ok or output.score is None:
                continue
            confidence = clamp(output.confidence or 0.5, 0.05, 1.0)
            effective = max(0.0, output.weight) * confidence
            if effective <= 0:
                continue
            weighted_sum += float(output.score) * effective
            weight_total += effective
            confidence_weighted += confidence * effective
            if output.bias == BIAS_BULLISH:
                bullish_weight += effective
            elif output.bias == BIAS_BEARISH:
                bearish_weight += effective
            votes.append({
                "key": key,
                "label": output.label,
                "score": round(float(output.score), 2),
                "bias": output.bias,
                "confidence": round(confidence, 3),
                "effective_weight": round(effective, 4),
                "contribution": 0.0,
            })

        if weight_total <= 0:
            return {
                "score": None,
                "bias": "neutral",
                "confidence": 0.0,
                "features": {"votes": [], "participation": 0, "agreement": 0.0},
                "notes": ["没有可用的方向性 Agent，共识不成立"],
            }

        score = clamp(weighted_sum / weight_total, 0.0, 100.0)
        for vote in votes:
            vote["contribution"] = round((vote["score"] - 50.0) * vote["effective_weight"] / weight_total, 3)

        # 分歧度：各票相对共识分的加权标准差；越小说明方向越一致。
        variance = sum(
            vote["effective_weight"] * (vote["score"] - score) ** 2 for vote in votes
        ) / weight_total
        dispersion = math.sqrt(max(0.0, variance))
        agreement = clamp(1.0 - dispersion / 30.0, 0.0, 1.0)
        bias = bias_from_score(score)
        dominant_weight = bullish_weight if bias == BIAS_BULLISH else (
            bearish_weight if bias == BIAS_BEARISH else max(bullish_weight, bearish_weight)
        )
        vote_share = dominant_weight / weight_total if weight_total > 0 else 0.0
        confidence = clamp(
            (confidence_weighted / weight_total) * 0.6 + vote_share * 0.25 + agreement * 0.15,
            0.1,
            0.95,
        )
        tilt_pct = clamp((score - 50.0) / 50.0 * CONSENSUS_MAX_TILT_PCT, -CONSENSUS_MAX_TILT_PCT,
                         CONSENSUS_MAX_TILT_PCT)

        risk_flags: List[str] = []
        sentiment = ctx.upstream.get("sentiment")
        if sentiment and sentiment.ok:
            heat = sentiment.features.get("volatility_heat")
            if isinstance(heat, (int, float)) and heat >= 1.35:
                risk_flags.append("波动放大")
        if agreement < 0.45:
            risk_flags.append("分歧偏高")

        return {
            "score": score,
            "bias": bias,
            "confidence": confidence,
            "features": {
                "votes": votes,
                "participation": len(votes),
                "agreement": agreement,
                "dispersion": dispersion,
                "vote_share": vote_share,
                "tilt_pct": tilt_pct,
                "risk_flags": risk_flags,
            },
            "notes": [
                f"{len(votes)} 个单元参与裁决，一致度 {agreement * 100:.0f}%，"
                f"倾向 {bias}（{score:.1f}）",
            ],
            "payload": {
                "score": round(score, 3),
                "bias": bias,
                "tilt_pct": round(tilt_pct, 4),
                "agreement": round(agreement, 4),
                "participation": len(votes),
                "votes": votes,
                "risk_flags": risk_flags,
            },
        }


def build_reasoning_payload(consensus: AgentOutput, ctx: AgentContext) -> Dict[str, Any]:
    """把共识输出折算为 ``build_ohlc_forecast`` 需要的 reasoning 结构。"""
    score = consensus.score if consensus.score is not None else 50.0
    kline = ctx.upstream.get("kline")
    weekly_trend = "flat"
    if kline is not None and kline.ok:
        weekly_trend = str(kline.features.get("weekly_trend") or "flat")
    if score >= 72:
        action = "strong_buy"
    elif score >= 58:
        action = "buy"
    elif score <= 28:
        action = "strong_sell"
    elif score <= 42:
        action = "reduce"
    else:
        action = "hold"
    return {"score": score, "action": action, "weekly_trend": weekly_trend}
