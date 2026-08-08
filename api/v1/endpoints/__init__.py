# -*- coding: utf-8 -*-
"""
===================================
API v1 Endpoints 模块初始化
===================================

职责：
1. 声明所有 endpoint 路由模块
"""

from api.v1.endpoints import (
    health,
    analysis,
    history,
    stocks,
    system_config,
    auth,
    agent,
    usage,
    portfolio,
    alerts,
    decision_signals,
    alphasift,
    news,
    news_link,
    screening,
    weather,
    pre_market,
    market_review,
    trend_eval,
    tracked_prediction,
    watchlist,
    system_cache,
)
__all__ = [
    "health",
    "analysis",
    "history",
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
]
