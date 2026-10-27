# -*- coding: utf-8 -*-
"""
报告模板层统一入口。

提供三类标准化报告的渲染函数：
- render_stock_card        : 单只个股价值评估卡片（Markdown）
- render_daily_review      : 收盘日报（Markdown）
- render_holdings_report   : 持仓专项报告（Markdown）
"""

from .value_assessment_card import render_stock_card, render_batch_cards
from .daily_review_report import render_daily_review
from .holdings_report import render_holdings_report

__all__ = [
    "render_stock_card",
    "render_batch_cards",
    "render_daily_review",
    "render_holdings_report",
]
