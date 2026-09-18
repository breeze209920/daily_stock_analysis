# -*- coding: utf-8 -*-
"""
===================================
API v1 Endpoints 模块初始化
===================================

职责：
1. 声明所有 endpoint 路由模块
"""

from api.v1.endpoints import (
    agent,
    alerts,
    alphasift,
    analysis,
    auth,
    decision_signals,
    grid,
    health,
    history,
    market_quant,
    market_review,
    news,
    news_link,
    portfolio,
    pre_market,
    screening,
    stock_categories,
    stocks,
    system_cache,
    system_config,
    tracked_prediction,
    trend_eval,
    usage,
    watchlist,
    weather,
)

__all__ = [
    "health",
    "analysis",
    "history",
    "market_quant",
    "stock_categories",
    "stocks",
    "system_config",
    "auth",
    "agent",
    "usage",
    "portfolio",
    "alerts",
    "decision_signals",
    "alphasift",
    "news",
    "news_link",
    "screening",
    "weather",
    "pre_market",
    "market_review",
    "trend_eval",
    "tracked_prediction",
    "watchlist",
    "system_cache",
    "grid",
]
