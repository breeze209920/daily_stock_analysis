# -*- coding: utf-8 -*-
"""结构化辩论模块测试（多空 + 风控三方 + 反思）。"""

from __future__ import annotations

import pytest

from src.agent.debate import debate_to_opinion, run_debate
from src.agent.protocols import AgentContext, AgentOpinion


def _opinion(name: str, signal: str, confidence: float) -> AgentOpinion:
    return AgentOpinion(
        agent_name=name,
        signal=signal,
        confidence=confidence,
        reasoning=f"{name} reasoning for {signal}",
    )


def test_bull_consensus_produces_buy():
    ctx = AgentContext(query="test", stock_code="600519")
    ctx.add_opinion(_opinion("technical", "buy", 0.8))
    ctx.add_opinion(_opinion("intel", "bullish", 0.7))
    result = run_debate(ctx)
    assert len(result.bull_points) == 2
    assert len(result.bear_points) == 0
    assert result.final_signal == "buy"
    assert result.final_confidence > 0.5
    assert result.risk_veto is False


def test_bear_consensus_produces_sell():
    ctx = AgentContext(query="test", stock_code="600519")
    ctx.add_opinion(_opinion("technical", "sell", 0.75))
    ctx.add_opinion(_opinion("risk", "bearish", 0.65))
    result = run_debate(ctx)
    assert result.final_signal == "sell"
    assert len(result.bear_points) == 2


def test_high_risk_veto_caps_signal_at_hold():
    ctx = AgentContext(query="test", stock_code="600519")
    ctx.add_opinion(_opinion("technical", "buy", 0.9))
    ctx.add_opinion(_opinion("intel", "buy", 0.85))
    ctx.add_risk_flag("fundamental", "业绩暴雷", severity="high")
    result = run_debate(ctx)
    assert result.risk_veto is True
    assert result.final_signal == "hold"
    assert "一票否决" in result.reflection


def test_disagreement_lowers_confidence():
    ctx = AgentContext(query="test", stock_code="600519")
    ctx.add_opinion(_opinion("technical", "buy", 0.9))
    ctx.add_opinion(_opinion("risk", "sell", 0.9))
    result = run_debate(ctx)
    assert result.final_signal == "hold"
    assert "分歧" in result.reflection
    assert result.final_confidence < 0.9


def test_empty_context_is_neutral():
    ctx = AgentContext(query="test", stock_code="600519")
    result = run_debate(ctx)
    assert result.final_signal == "hold"
    assert result.final_confidence == 0.5
    assert result.to_summary()


def test_debate_to_opinion_preserves_contract():
    ctx = AgentContext(query="test", stock_code="600519")
    ctx.add_opinion(_opinion("technical", "buy", 0.8))
    result = run_debate(ctx)
    opinion = debate_to_opinion(result)
    assert opinion.agent_name == "debate"
    assert opinion.signal in {"buy", "hold", "sell"}
    assert 0.0 <= opinion.confidence <= 1.0
    assert opinion.raw_data["debate"] is True
    assert len(opinion.reasoning) <= 800


def test_debate_does_not_mutate_ctx_opinions():
    ctx = AgentContext(query="test", stock_code="600519")
    ctx.add_opinion(_opinion("technical", "buy", 0.8))
    before = list(ctx.opinions)
    run_debate(ctx)
    assert ctx.opinions == before


def test_debate_summary_truncated():
    ctx = AgentContext(query="test", stock_code="600519")
    for i in range(50):
        ctx.add_opinion(_opinion(f"agent{i}", "buy", 0.7))
    result = run_debate(ctx)
    assert len(result.to_summary()) <= 800
