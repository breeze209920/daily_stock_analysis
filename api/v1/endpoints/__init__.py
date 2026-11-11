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
    "grid",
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
    "news_capture",
    "notifications",
    "platform_activity",
    "platform_events",
    "platform_favorites",
    "platform_settings",
    "platform_auth",
    "platform_backtests",
    "platform_brokers",
    "platform_credentials",
    "platform_fundamentals",
    "platform_instruments",
    "platform_market_data",
    "platform_orders",
    "platform_runtime",
    "platform_settings",
    "platform_strategies",
    "platform_sync",
    "platform_universes",
    "platform_users",
    "platform_watchlist",
    "playbook",
    "portfolio",
    "portfolio_exposure",
    "pre_market",
    "prompts",
    "recommendation",
    "reconciliation",
    "risk",
    "robot",
    "sanctum_hub",
    "sanctum_seat",
    "sanctum_workbench",
    "screening",
    "shadow_trading",
    "short_term_review",
    "stock_categories",
    "stocks",
    "system_cache",
    "system_config",
    "system_tree",
    "system_version",
    "tracked_prediction",
    "trend_eval",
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
