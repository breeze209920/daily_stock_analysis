# -*- coding: utf-8 -*-
"""
===================================
API v1 Endpoints 模块初始化
===================================

职责：
1. 按需声明所有 endpoint 路由模块
"""

from importlib import import_module

__all__ = [
    "agent",
    "alerts",
    "alphasift",
    "analysis",
    "auth",
    "backtest_experiments",
    "call_auction",
    "decision_signals",
    "dragon_catch",
    "evaluation_metrics",
    "health",
    "history",
    "jiayi_score",
    "kline",
    "market_review",
    "market_quant",
    "market_watch",
    "new_stocks",
    "news",
    "news_link",
    "notifications",
    "platform_activity",
    "platform_auth",
    "platform_events",
    "platform_favorites",
    "platform_settings",
    "platform_sync",
    "platform_users",
    "platform_watchlist",
    "playbook",
    "portfolio",
    "pre_market",
    "prompts",
    "recommendation",
    "reconciliation",
    "risk",
    "robot",
    "screening",
    "short_term_review",
    "stock_categories",
    "stocks",
    "system_cache",
    "system_config",
    "system_tree",
    "system_version",
    "tracked_prediction",
    "trend_eval",
    "unified_monitor",
    "unified_watchlist",
    "ui_text",
    "usage",
    "value_assessment",
    "watchlist",
    "weather",
    "weight_trend_logs",
]


def __getattr__(name: str):
    if name in __all__:
        return import_module(f"{__name__}.{name}")
    raise AttributeError(name)
