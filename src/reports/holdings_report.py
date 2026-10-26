# -*- coding: utf-8 -*-
"""
持仓专项评估报告模板。

render_holdings_report(report_data) -> str  标准化 Markdown 持仓报告
"""
from typing import Any, Dict, List


def _safe_float(v: Any, decimals: int = 2) -> str:
    try:
        return f"{float(v):.{decimals}f}"
    except (TypeError, ValueError):
        return "-"


def render_holdings_report(report_data: Dict[str, Any]) -> str:
    """
    渲染持仓专项评估报告。

    report_data 字段说明：
        trade_date       str     评估日期
        total_holdings   int     持仓总只数
        avg_score        float   持仓平均评估分
        high_count       int     高价值只数
        medium_count     int     中等价值只数
        low_count        int     低价值只数
        stop_alert_count int     触及或逼近止损的只数（risk_pct <= 3%）
        stocks           list    持仓个股详情列表，每项含：
            code         str     股票代码
            name         str     股票名称
            score        float   当前评估分
            rating       str     high / medium / low
            decision     str     buy / hold / avoid
            price        float   当前价格
            buy_price    float   持仓成本价（来自 LockedStocks）
            pnl_pct      float   当前浮动盈亏 % = (price - buy_price) / buy_price * 100
            stop_price   float   止损价
            risk_pct     float   距止损距离 % = (price - stop_price) / price * 100
            support_price float  支撑价
            resistance_price float 阻力价
            hold_signal  str     持有信号文字
            sell_signal  str     卖出信号文字
            score_change float   与上次评估的分差（可选）
    """
    date = report_data.get("trade_date", "未知日期")
    total = report_data.get("total_holdings", 0)
    avg_score = report_data.get("avg_score")
    high = report_data.get("high_count", 0)
    medium = report_data.get("medium_count", 0)
    low = report_data.get("low_count", 0)
    stop_alert = report_data.get("stop_alert_count", 0)
    stocks: List[Dict] = report_data.get("stocks") or []

    rating_icon = {"high": "🟢", "medium": "🟡", "low": "🔴"}
    decision_label = {"buy": "✅ 值得入手", "hold": "⚠️ 观望", "avoid": "❌ 应当离场"}

    lines = [
        f"# 💼 持仓专项评估报告 · {date}",
        "",
        "## 整体持仓风险概览",
        "",
        "| 指标 | 数值 |",
        "|------|------|",
        f"| 持仓总只数 | **{total}** 只 |",
        f"| 持仓平均评分 | **{_safe_float(avg_score, 1)}** 分 |",
        f"| 🟢 高价值 | {high} 只 |",
        f"| 🟡 中等价值 | {medium} 只 |",
        f"| 🔴 低价值 | {low} 只 |",
        f"| 🚨 逼近止损警告 | {'**' if stop_alert > 0 else ''}{stop_alert} 只{'**' if stop_alert > 0 else ''} |",
        "",
    ]

    if not stocks:
        lines.append("_暂无持仓数据_")
        return "\n".join(lines)

    # 按风险从高到低排序（risk_pct 越小越危险）
    def sort_key(s: Dict) -> tuple:
        risk = s.get("risk_pct")
        score = s.get("score") or 0
        risk_sort = float(risk) if risk is not None else 999.0
        return (risk_sort, -score)

    sorted_stocks = sorted(stocks, key=sort_key)

    lines.append("## 持仓个股详情")
    lines.append("")

    for s in sorted_stocks:
        code = s.get("code", "")
        name = s.get("name", code)
        rating = s.get("rating", "")
        score = s.get("score")
        decision = s.get("decision", "")
        price = s.get("price")
        buy_price = s.get("buy_price")
        pnl_pct = s.get("pnl_pct")
        stop = s.get("stop_price")
        risk = s.get("risk_pct")
        support = s.get("support_price")
        resistance = s.get("resistance_price")
        hold_signal = s.get("hold_signal", "")
        sell_signal = s.get("sell_signal", "")
        score_change = s.get("score_change")

        icon = rating_icon.get(rating, "⚪")
        dec_label = decision_label.get(decision, decision)

        # 风险标注
        if risk is not None and float(risk) <= 3.0:
            risk_tag = " 🚨 **逼近止损！**"
        elif risk is not None and float(risk) <= 8.0:
            risk_tag = " ⚠️ 注意止损"
        else:
            risk_tag = ""

        # 盈亏显示
        pnl_str = ""
        if pnl_pct is not None:
            arrow = "▲" if float(pnl_pct) >= 0 else "▼"
            pnl_str = f" | 浮盈亏 {arrow}{abs(float(pnl_pct)):.2f}%"

        # 评分变化
        score_change_str = ""
        if score_change is not None:
            diff = float(score_change)
            arrow = "↑" if diff > 0 else ("↓" if diff < 0 else "─")
            score_change_str = f"（{arrow}{abs(diff):.1f}）"

        lines += [
            f"### {icon} {name}（{code}）| {_safe_float(score, 1)}分{score_change_str} · {rating}",
            "",
            f"- 📈 **价值分析**：当前评分 {_safe_float(score, 1)} 分，评级 **{rating}**，建议 {dec_label}",
            f"- 💵 **价格信息**：现价 {_safe_float(price)}"
            + (f" / 成本 {_safe_float(buy_price)}" if buy_price is not None else "")
            + pnl_str,
            f"- ⚠️ **风险评估**：距止损价 {_safe_float(risk, 1)}%"
            + f"，止损价 {_safe_float(stop)}"
            + risk_tag,
            f"- 🛡️ **关键价位**：支撑 {_safe_float(support)} | 阻力 {_safe_float(resistance)}",
        ]
        if hold_signal:
            lines.append(f"- 📌 **持有信号**：{hold_signal}")
        if sell_signal:
            lines.append(f"- 🚨 **卖出信号**：{sell_signal}")
        lines.append("")

    lines += [
        "---",
        f"_持仓专项报告 · {date} 自动生成_",
    ]

    return "\n".join(lines)
