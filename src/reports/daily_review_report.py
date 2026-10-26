# -*- coding: utf-8 -*-
"""
收盘价值评估日报模板。

render_daily_review(report_data) -> str  标准化 Markdown 日报
"""
from typing import Any, Dict, List


def _safe_int(v: Any) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def _safe_float(v: Any, decimals: int = 1) -> str:
    try:
        return f"{float(v):.{decimals}f}"
    except (TypeError, ValueError):
        return "-"


def render_daily_review(report_data: Dict[str, Any]) -> str:
    """
    渲染收盘价值评估日报。

    report_data 字段说明：
        trade_date        str       交易日期，如 "2026-08-13"
        total             int       已评估个股总数
        high_count        int       高价值数量（score >= 62）
        medium_count      int       中等价值数量
        low_count         int       低价值数量
        avg_score         float     今日平均评估分
        avg_score_prev    float     前一日平均评估分（可选，用于对比）
        top_upgrades      list      评分提升最大的个股（最多5只），每项含 code/name/score/prev_score/change
        top_downgrades    list      评分下降最大的个股（最多5只），同上
        holdings_summary  list      当日持仓股摘要，每项含 code/name/score/rating/decision/stop_price/risk_pct
        pre_count         int       盘前评估数量
        close_count       int       收盘评估数量
        cycle_complete    bool      盘前+收盘是否均已完成
    """
    date = report_data.get("trade_date", "未知日期")
    total = _safe_int(report_data.get("total", 0))
    high = _safe_int(report_data.get("high_count", 0))
    medium = _safe_int(report_data.get("medium_count", 0))
    low = _safe_int(report_data.get("low_count", 0))
    avg_score = report_data.get("avg_score")
    avg_prev = report_data.get("avg_score_prev")
    pre_count = _safe_int(report_data.get("pre_count", 0))
    close_count = _safe_int(report_data.get("close_count", 0))
    cycle_complete = report_data.get("cycle_complete", False)
    top_upgrades: List[Dict] = report_data.get("top_upgrades") or []
    top_downgrades: List[Dict] = report_data.get("top_downgrades") or []
    holdings: List[Dict] = report_data.get("holdings_summary") or []

    # 均分变化
    score_change_str = ""
    if avg_score is not None and avg_prev is not None:
        diff = float(avg_score) - float(avg_prev)
        arrow = "▲" if diff > 0 else ("▼" if diff < 0 else "─")
        score_change_str = f"（{arrow}{abs(diff):.1f}）"

    # 评估周期完成标志
    cycle_icon = "✅ 完整" if cycle_complete else "⚠️ 不完整"

    lines = [
        f"# 📊 {date} 价值评估日报",
        "",
        "## 今日概览",
        "",
        "| 指标 | 数值 |",
        "|------|------|",
        f"| 已评估个股 | **{total}** 只 |",
        f"| 🟢 高价值（≥62分） | **{high}** 只 |",
        f"| 🟡 中等价值（45-62分） | **{medium}** 只 |",
        f"| 🔴 低价值（<45分） | **{low}** 只 |",
        f"| 平均评估分 | **{_safe_float(avg_score)}**{score_change_str} |",
        f"| 盘前评估 | {pre_count} 只 |",
        f"| 收盘评估 | {close_count} 只 |",
        f"| 评估周期 | {cycle_icon} |",
        "",
    ]

    # 评级上升 Top5
    if top_upgrades:
        lines += ["## 📈 评分提升 Top5（机会关注）", ""]
        lines += ["| 股票 | 代码 | 本日分 | 昨日分 | 变化 |",
                  "|------|------|--------|--------|------|"]
        for item in top_upgrades[:5]:
            change_val = item.get("change", 0)
            lines.append(
                f"| {item.get('name','')} | {item.get('code','')} | "
                f"{_safe_float(item.get('score'))} | "
                f"{_safe_float(item.get('prev_score'))} | "
                f"+{_safe_float(change_val)} |"
            )
        lines.append("")

    # 评级下降 Top5
    if top_downgrades:
        lines += ["## 📉 评分下降 Top5（风险关注）", ""]
        lines += ["| 股票 | 代码 | 本日分 | 昨日分 | 变化 |",
                  "|------|------|--------|--------|------|"]
        for item in top_downgrades[:5]:
            change_val = item.get("change", 0)
            lines.append(
                f"| {item.get('name','')} | {item.get('code','')} | "
                f"{_safe_float(item.get('score'))} | "
                f"{_safe_float(item.get('prev_score'))} | "
                f"{_safe_float(change_val)} |"
            )
        lines.append("")

    # 持仓股摘要
    if holdings:
        lines += ["## 💼 持仓股评估摘要", ""]
        lines += ["| 股票 | 代码 | 评级 | 评分 | 操作建议 | 止损距离 |",
                  "|------|------|------|------|----------|----------|"]
        rating_icon = {"high": "🟢", "medium": "🟡", "low": "🔴"}
        decision_map = {"buy": "入手", "hold": "观望", "avoid": "远离"}
        for h in holdings:
            r = h.get("rating", "")
            d = h.get("decision", "")
            risk = h.get("risk_pct")
            risk_str = f"{_safe_float(risk)}%" if risk is not None else "-"
            lines.append(
                f"| {h.get('name','')} | {h.get('code','')} | "
                f"{rating_icon.get(r,'⚪')}{r} | "
                f"{_safe_float(h.get('score'))} | "
                f"{decision_map.get(d, d)} | "
                f"{risk_str} |"
            )
        lines.append("")

    lines += [
        "---",
        f"_本报告由系统自动生成 · {date} 收盘后_",
    ]

    return "\n".join(lines)
