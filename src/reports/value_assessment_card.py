# -*- coding: utf-8 -*-
"""
单只个股价值评估卡片模板。

render_stock_card(assessment)   -> str  单股 Markdown 卡片
render_batch_cards(assessments) -> str  多股聚合 Markdown
"""
from typing import Any, Dict, List

_RATING_EMOJI = {"high": "🟢", "medium": "🟡", "low": "🔴"}
_DECISION_EMOJI = {"buy": "✅ 值得入手", "hold": "⚠️ 不建议入手", "avoid": "❌ 完全远离"}


def _pct(val: Any) -> str:
    try:
        return f"{float(val):+.2f}%"
    except (TypeError, ValueError):
        return "-"


def _price(val: Any) -> str:
    try:
        return f"{float(val):.2f}"
    except (TypeError, ValueError):
        return "-"


def _score(val: Any) -> str:
    try:
        return f"{float(val):.1f}"
    except (TypeError, ValueError):
        return "-"


def render_stock_card(assessment: Dict[str, Any]) -> str:
    """渲染单只个股的价值评估 Markdown 卡片。"""
    code = assessment.get("code", "")
    name = assessment.get("name", code)
    rating = assessment.get("rating") or "pending"
    score_val = assessment.get("score")
    price = _price(assessment.get("price"))
    change = _pct(assessment.get("change_pct"))
    emoji = _RATING_EMOJI.get(rating, "⚪")
    decision_label = _DECISION_EMOJI.get(assessment.get("decision", ""), "")
    trade_date = assessment.get("trade_date", "")
    session_label = assessment.get("session_label", "")
    stale = assessment.get("stale", False)
    stale_hint = " ⚠️ 数据非当日" if stale else ""

    factors = assessment.get("factors") or {}
    factor_lines = []
    weight_map = {"trend": ("趋势", "25%"), "momentum": ("动量", "20%"),
                  "position": ("位置", "20%"), "volume": ("量能", "15%"),
                  "market": ("大盘", "20%")}
    for key, (label, weight) in weight_map.items():
        val = factors.get(key)
        factor_lines.append(f"  - {label}({weight}): {_score(val)}")

    hold_signal = assessment.get("hold_signal", "")
    sell_signal = assessment.get("sell_signal", "")
    support = _price(assessment.get("support_price"))
    resistance = _price(assessment.get("resistance_price"))
    stop = _price(assessment.get("stop_price"))

    lines = [
        f"### {emoji} {name}（{code}）| {_score(score_val)}分 · {assessment.get('rating_label', rating)}{stale_hint}",
        f"- 📅 评估日期：{trade_date} {session_label}",
        f"- 💵 现价：{price}  涨跌：{change}",
        f"- 🎯 操作建议：{decision_label}",
        "- 📊 五维因子：",
    ] + factor_lines + [
        f"- 🛡️ 关键价位：支撑 {support} | 阻力 {resistance} | 止损 {stop}",
    ]
    if hold_signal:
        lines.append(f"- 📌 持有信号：{hold_signal}")
    if sell_signal:
        lines.append(f"- 🚨 卖出信号：{sell_signal}")

    return "\n".join(lines)


def render_batch_cards(assessments: List[Dict[str, Any]]) -> str:
    """渲染多只个股的评估卡片聚合（按评级排序）。"""
    if not assessments:
        return "_暂无评估数据_"
    order = {"high": 0, "medium": 1, "low": 2}
    sorted_list = sorted(
        assessments,
        key=lambda x: (order.get(x.get("rating", "low"), 3), -(x.get("score") or 0))
    )
    return "\n\n---\n\n".join(render_stock_card(a) for a in sorted_list)
