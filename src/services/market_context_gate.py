# -*- coding: utf-8 -*-
"""
P1 大盘环境门禁服务 (Market Context Gate)

在个股量化评分前注入市场环境修正因子，防止在大盘系统性下行时
给出个股做多信号。

门禁模式：
- bull：大盘强势，多头信号增益（score_multiplier=1.1）
- neutral：中性市场（score_multiplier=1.0）
- defense：防守模式，多头信号置信度降低（score_multiplier=0.85）
- bear：熊市门禁，禁止做多（score_multiplier=0.7, suppress_buy=True）

使用方式：
    from src.services.market_context_gate import evaluate_market_gate, MarketGateResult
    gate = evaluate_market_gate(market_summary)
    # gate.suppress_buy 为 True 时注入 context_snapshot["market_gate_mode"] = "bear"

context_snapshot 写入字段：
    market_gate_mode: str  # bull/neutral/defense/bear
    market_gate_reason: str  # 触发原因说明
    market_gate_score_multiplier: float  # 分数乘数
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, Literal, Optional

logger = logging.getLogger(__name__)

GateMode = Literal["bull", "neutral", "defense", "bear"]


@dataclass
class MarketGateResult:
    """大盘环境门禁评估结果。"""
    gate_mode: GateMode
    score_multiplier: float          # 作用于个股 final_score 的乘数
    suppress_buy: bool               # 是否禁止做多信号（注入 coherence guard）
    reason: str
    raw_inputs: Dict[str, Any] = field(default_factory=dict)

    def to_context_fields(self) -> Dict[str, Any]:
        """转化为注入 context_snapshot 的字段。"""
        return {
            "market_gate_mode": self.gate_mode,
            "market_gate_reason": self.reason,
            "market_gate_score_multiplier": self.score_multiplier,
            "market_gate_suppress_buy": self.suppress_buy,
        }


def evaluate_market_gate(
    market_summary: Optional[Dict[str, Any]] = None,
) -> MarketGateResult:
    """
    根据大盘摘要评估当前市场门禁模式。

    Args:
        market_summary: 大盘环境摘要字典，支持以下字段（均为可选，缺失时降级为中性）：
            index_change_pct (float): 当日大盘主要指数涨跌幅（如上证综指）
            consecutive_down_days (int): 大盘连续下跌天数
            advance_decline_ratio (float): 涨跌家数比（涨家数/跌家数）
            sentiment_index (float): 0-100 市场情绪指数（越低越悲观）
            market_region (str): 市场区域（cn/hk/us 等，默认 cn）

    Returns:
        MarketGateResult 包含门禁模式、分数乘数、是否压制做多及触发原因。
    """
    if not market_summary:
        return MarketGateResult(
            gate_mode="neutral",
            score_multiplier=1.0,
            suppress_buy=False,
            reason="无大盘摘要数据，默认中性门禁",
        )

    idx_chg = _safe_float(market_summary.get("index_change_pct"), 0.0)
    consec_down = _safe_int(market_summary.get("consecutive_down_days"), 0)
    ad_ratio = _safe_float(market_summary.get("advance_decline_ratio"), 1.0)
    sentiment = _safe_float(market_summary.get("sentiment_index"), 50.0)

    raw = {
        "index_change_pct": idx_chg,
        "consecutive_down_days": consec_down,
        "advance_decline_ratio": ad_ratio,
        "sentiment_index": sentiment,
    }

    # ── 熊市门禁（最高优先级）──────────────────────────────────────
    # 触发条件（OR）：
    # 1. 当日大盘跌幅 > 2.5%
    # 2. 大盘连续下跌 >= 3 天 且 今日跌幅 > 1.0%
    # 3. 大盘连续下跌 >= 2 天 且 今日跌幅 > 0.8%（P2优化：接受早期衣褶下行信号）
    # 4. 市场情绪指数 < 20（极度悲观）
    bear_reasons = []
    if idx_chg <= -2.5:
        bear_reasons.append(f"大盘重挫{idx_chg:.1f}%")
    if consec_down >= 3 and idx_chg <= -1.0:
        bear_reasons.append(f"连续下跌{consec_down}日且今日续跌{idx_chg:.1f}%")
    if consec_down >= 2 and idx_chg <= -0.8:
        bear_reasons.append(f"连跌{consec_down}日+今日跌{idx_chg:.1f}%（连续冷却门禁）")
    if sentiment < 20:
        bear_reasons.append(f"情绪指数{sentiment:.0f}极度悲观")

    if bear_reasons:
        reason = "熊市门禁触发：" + "，".join(bear_reasons)
        logger.info("[MarketGate] bear mode: %s", reason)
        return MarketGateResult("bear", 0.7, True, reason, raw)

    # ── 防守模式 ──────────────────────────────────────────────────
    # 触发条件（OR）：
    # 1. 当日大盘跌幅 > 1.5%
    # 2. 情绪指数 < 30
    # 3. 涨跌家数比 < 0.5（跌家数是涨家数的 2 倍以上）
    # 4. 连续下跌 >= 2 天 且 今日跌 >= 0.5%（P2优化：连跌2天即上防守）
    defense_reasons = []
    if idx_chg <= -1.5:
        defense_reasons.append(f"大盘下跌{idx_chg:.1f}%")
    if sentiment < 30:
        defense_reasons.append(f"情绪指数{sentiment:.0f}偏低")
    if ad_ratio < 0.5:
        defense_reasons.append(f"涨跌比{ad_ratio:.2f}（跌强涨弱）")
    if consec_down >= 2 and idx_chg <= -0.5:
        defense_reasons.append(f"连跌{consec_down}日+今日跌{idx_chg:.1f}%（预防性防守）")

    if defense_reasons:
        reason = "防守模式：" + "，".join(defense_reasons)
        logger.info("[MarketGate] defense mode: %s", reason)
        return MarketGateResult("defense", 0.85, False, reason, raw)

    # ── 牛市增益模式 ───────────────────────────────────────────────
    # 触发条件（AND）：大盘涨幅 >= 1.0% 且 涨跌比 >= 2.0
    if idx_chg >= 1.0 and ad_ratio >= 2.0:
        reason = f"大盘强势涨{idx_chg:.1f}%，涨跌比{ad_ratio:.2f}"
        logger.info("[MarketGate] bull mode: %s", reason)
        return MarketGateResult("bull", 1.1, False, reason, raw)

    # ── 中性模式（默认）──────────────────────────────────────────
    return MarketGateResult(
        gate_mode="neutral",
        score_multiplier=1.0,
        suppress_buy=False,
        reason=f"中性市场（大盘{idx_chg:+.1f}%，情绪{sentiment:.0f}，涨跌比{ad_ratio:.2f}）",
        raw_inputs=raw,
    )


def inject_gate_into_context(
    context_snapshot: Dict[str, Any],
    market_summary: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    评估大盘门禁并将结果字段注入 context_snapshot。
    这是在分析流程中使用的便捷入口。

    Args:
        context_snapshot: 现有 context 快照（会被就地更新）
        market_summary: 大盘摘要，传 None 时跳过门禁注入

    Returns:
        更新后的 context_snapshot（原地修改并返回）
    """
    if not market_summary:
        return context_snapshot

    gate = evaluate_market_gate(market_summary)
    context_snapshot.update(gate.to_context_fields())

    if gate.suppress_buy:
        logger.warning(
            "[MarketGate] suppress_buy=True, mode=%s reason=%s",
            gate.gate_mode, gate.reason,
        )

    return context_snapshot


def _safe_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
