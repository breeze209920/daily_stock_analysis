# -*- coding: utf-8 -*-
"""
多空辩论 + 风控三方评估 + 反思闭环
=========================================================

借鉴 ``simonlin1212/TradingAgents-astock``（Apache-2.0）的多 Agent 辩论思想，
但做一个**零额外 LLM 调用、确定性、可测试**的轻量实现：基于流水线已产出的
结构化 opinions，用规则合成多空论点、三方风控视角与反思结论，产出一条
``AgentOpinion`` 供 DecisionAgent 消费。

为什么不额外调用 LLM：
- 本系统 orchestrator 已有 quick/standard/full/specialist 多档 LLM 流水线，
  再加 N 轮辩论 LLM 会显著增加成本与超时风险；
- 辩论的价值在这里是"把已有信号显式对立化、让风控一票否决显性化"，这一步
  用确定性规则即可完成且可审计、可回归。

A 股语境对齐（来自 TradingAgents-astock）：
- 多空双方论点必须引用具体依据（signal + reasoning）；
- 风控三方（aggressive/conservative/neutral）中 conservative 拥有一票否决：
  任一 high severity 风险存在时，最终信号不高于 hold；
- 反思：当多空分歧大（信号不一致）或置信度分散时，下调结论置信度。

输出意见 agent_name="debate"，不覆盖任何既有 opinion。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from src.agent.protocols import AgentContext, AgentOpinion

logger = logging.getLogger(__name__)

BULL = "bull"
BEAR = "bear"
RISK_AGGRESSIVE = "aggressive"
RISK_CONSERVATIVE = "conservative"
RISK_NEUTRAL = "neutral"

_BULLISH_SIGNALS = {"buy", "strong_buy", "bullish", "up", "long"}
_BEARISH_SIGNALS = {"sell", "strong_sell", "bearish", "down", "short"}


@dataclass
class DebatePoint:
    """一条辩论论点。"""

    side: str
    source_agent: str
    signal: str
    confidence: float
    reasoning: str


@dataclass
class DebateResult:
    """辩论与反思的完整结论。"""

    bull_points: List[DebatePoint] = field(default_factory=list)
    bear_points: List[DebatePoint] = field(default_factory=list)
    risk_views: Dict[str, str] = field(default_factory=dict)
    reflection: str = ""
    final_signal: str = "hold"
    final_confidence: float = 0.5
    risk_veto: bool = False

    def to_summary(self) -> str:
        """生成给 DecisionAgent 的自然语言纪要（≤800 字，避免挤占上下文）。"""
        lines: List[str] = []
        lines.append("[Debate] 多头论点:")
        for p in self.bull_points:
            lines.append(f"  - {p.source_agent}: {p.signal} ({p.confidence:.2f}) {p.reasoning[:120]}")
        lines.append("[Debate] 空头论点:")
        for p in self.bear_points:
            lines.append(f"  - {p.source_agent}: {p.signal} ({p.confidence:.2f}) {p.reasoning[:120]}")
        lines.append("[Debate] 风控三方:")
        for side in (RISK_AGGRESSIVE, RISK_NEUTRAL, RISK_CONSERVATIVE):
            if side in self.risk_views:
                lines.append(f"  - {side}: {self.risk_views[side]}")
        lines.append(f"[Debate] 反思: {self.reflection}")
        lines.append(
            f"[Debate] 结论: signal={self.final_signal}, confidence={self.final_confidence:.2f}, "
            f"risk_veto={self.risk_veto}"
        )
        summary = "\n".join(lines)
        return summary[:800]


def _classify(signal: str) -> int:
    """信号 → 方向分：+1 看多 / -1 看空 / 0 中性。"""
    s = (signal or "").strip().lower()
    if s in _BULLISH_SIGNALS:
        return 1
    if s in _BEARISH_SIGNALS:
        return -1
    return 0


def _high_severity_risk(ctx: AgentContext) -> bool:
    return any(
        str(rf.get("severity", "")).lower() in {"high", "critical", "严重", "高"}
        for rf in (ctx.risk_flags or [])
        if isinstance(rf, dict)
    )


def _resolve_signal(score: float, confidence: float) -> str:
    """方向分 + 置信度 → 三态信号（保守，不做激进翻转）。"""
    if score > 0 and confidence >= 0.45:
        return "buy"
    if score < 0 and confidence >= 0.45:
        return "sell"
    return "hold"


def run_debate(ctx: AgentContext) -> DebateResult:
    """基于已有 opinions 与 risk_flags 运行一次结构化辩论。

    纯函数式，不修改 ``ctx.opinions``；调用方决定是否注入产出。
    """
    result = DebateResult()

    for op in ctx.opinions or []:
        direction = _classify(op.signal)
        point = DebatePoint(
            side=BULL if direction > 0 else BEAR,
            source_agent=op.agent_name or "unknown",
            signal=op.signal or "hold",
            confidence=float(op.confidence or 0.0),
            reasoning=op.reasoning or "",
        )
        if direction > 0:
            result.bull_points.append(point)
        elif direction < 0:
            result.bear_points.append(point)

    # 三方风控视角：aggressive 看上行空间、conservative 看下行的高风险、
    # neutral 看多空是否均衡。conservative 拥有 high-severity 一票否决。
    veto = _high_severity_risk(ctx)
    n_bull, n_bear = len(result.bull_points), len(result.bear_points)
    result.risk_views = {
        RISK_AGGRESSIVE: f"多头依据{n_bull}条，上行观点{'占优' if n_bull > n_bear else '不足'}",
        RISK_NEUTRAL: f"多空对比 {n_bull}:{n_bear}，{'分歧显著' if n_bull and n_bear else '方向集中或信号不足'}",
        RISK_CONSERVATIVE: (
            "发现高风险项，建议信号不高于 hold" if veto else "无高风险项，保留原信号空间"
        ),
    }
    result.risk_veto = veto

    # 反思：信号不一致或置信度分散 → 下调置信度。
    signals = [op.signal for op in (ctx.opinions or [])]
    directions = {_classify(s) for s in signals}
    disagrees = len(directions - {0}) >= 2
    confidences = [float(op.confidence or 0.0) for op in (ctx.opinions or [])]
    spread = (max(confidences) - min(confidences)) if confidences else 0.0

    bull_conf = sum(p.confidence for p in result.bull_points) / n_bull if n_bull else 0.0
    bear_conf = sum(p.confidence for p in result.bear_points) / n_bear if n_bear else 0.0
    # 净方向分：多头平均信心 - 空头平均信心，符号即方向，幅度即强度。
    net_score = (bull_conf - bear_conf) if (n_bull or n_bear) else 0.0
    net_score = max(-1.0, min(1.0, net_score))

    # 信心取主导方向的平均置信度：纯多头/纯空头共识不应被反向的 0 票腰斩。
    if n_bull and not n_bear:
        final_conf = bull_conf
    elif n_bear and not n_bull:
        final_conf = bear_conf
    elif n_bull or n_bear:
        final_conf = (bull_conf + bear_conf) / 2
    else:
        final_conf = 0.5
    if disagrees:
        final_conf *= 0.8
    if spread > 0.4:
        final_conf *= 0.9
    if veto:
        final_conf *= 0.85
    final_conf = max(0.0, min(1.0, final_conf))

    result.reflection = (
        f"多空依据 {n_bull}:{n_bear}；净方向分 {net_score:+.2f}；"
        + ("存在分歧，置信度下调；" if disagrees else "")
        + ("置信度分散，微幅下调；" if spread > 0.4 else "")
        + ("风控一票否决，信号封顶 hold。" if veto else "无风控否决。")
    )

    result.final_signal = _resolve_signal(net_score, final_conf)
    if veto and result.final_signal == "buy":
        result.final_signal = "hold"
    result.final_confidence = round(final_conf, 4)
    return result


def debate_to_opinion(result: DebateResult) -> AgentOpinion:
    """把辩论结论封装为一条 AgentOpinion，供 DecisionAgent 自动消费。"""
    opinion = AgentOpinion(
        agent_name="debate",
        signal=result.final_signal,
        confidence=result.final_confidence,
        reasoning=result.to_summary(),
    )
    opinion.raw_data = {
        "debate": True,
        "risk_veto": result.risk_veto,
        "bull_count": len(result.bull_points),
        "bear_count": len(result.bear_points),
    }
    return opinion


__all__ = ["DebatePoint", "DebateResult", "run_debate", "debate_to_opinion"]
