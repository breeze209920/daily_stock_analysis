# -*- coding: utf-8 -*-
"""
===================================
API v1 路由聚合
===================================

职责：
1. 聚合 v1 版本的所有 endpoint 路由
2. 统一添加 /api/v1 前缀
"""

from fastapi import APIRouter

from api.v1.endpoints import (
    agent,
    alerts,
    alphasift,
    news,
    news_link,
    analysis,
    auth,
    decision_signals,
    health,
    history,
    kline,
    portfolio,
    stocks,
    value_assessment,
    system_config,
    usage,
    screening,
    weather,
    pre_market,
    market_review,
    trend_eval,
    tracked_prediction,
    watchlist,
    notifications,
    market_watch,
    broker_ths,
    system_cache,
)
from api import locked_stocks

# 创建 v1 版本主路由。
# /api/v1 前缀在 api.app 挂载，避免新版 FastAPI 误判子路由 "" 为 empty path。
router = APIRouter()

router.include_router(
    auth.router,
    prefix="/auth",
    tags=["Auth"]
)

router.include_router(
    weather.router, prefix="/weather", tags=["weather"]
)
router.include_router(
    system_cache.router, prefix="/system/cache", tags=["System-Cache"]
)
router.include_router(
    pre_market.router,
    prefix="/pre-market",
    tags=["Pre-Market"],
)
router.include_router(
    market_review.router,
    prefix="/market-review",
    tags=["Market Review"],
)
router.include_router(
    trend_eval.router,
    prefix="/trend-eval",
    tags=["Trend Eval"],
)
router.include_router(
    tracked_prediction.router, prefix="/predictions/track", tags=["prediction"]
)

router.include_router(
    agent.router,
    prefix="/agent",
    tags=["Agent"]
)

router.include_router(
    analysis.router,
    prefix="/analysis",
    tags=["Analysis"]
)

router.include_router(
    screening.router,
    prefix="/screening",
    tags=["Screening"]
)

router.include_router(
    history.router,
    prefix="/history",
    tags=["History"]
)

router.include_router(
    stocks.router,
    prefix="/stocks",
    tags=["Stocks"]
)

router.include_router(
    value_assessment.router,
    prefix="/stocks",
    tags=["Stocks"]
)

router.include_router(
    system_config.router,
    prefix="/system",
    tags=["SystemConfig"]
)

router.include_router(
    usage.router,
    prefix="/usage",
    tags=["Usage"]
)

router.include_router(
    portfolio.router,
    prefix="/portfolio",
    tags=["Portfolio"]
)

router.include_router(
    alerts.router,
    prefix="/alerts",
    tags=["Alerts"]
)

router.include_router(
    decision_signals.router,
    prefix="/decision-signals",
    tags=["DecisionSignals"]
)

router.include_router(
    alphasift.router,
    prefix="/alphasift",
    tags=["AlphaSift"]
)

router.include_router(
    news.router,
    prefix="/news",
    tags=["News"]
)

router.include_router(
    news_link.router,
    prefix="/news-link",
    tags=["News Link"],
)

router.include_router(
    kline.router,
    tags=["KLine", "Realtime"],
)

router.include_router(
    health.router,
    tags=["Health"]
)

router.include_router(
    watchlist.router,
    prefix="/watchlist",
    tags=["Watchlist"],
)

router.include_router(
    notifications.router,
    tags=["Notifications"],
)

router.include_router(
    market_watch.router,
    prefix="/market-watch",
    tags=["Market Watch"],
)

router.include_router(
    locked_stocks.router,
    tags=["Locked Stocks"],
)

router.include_router(
    broker_ths.router,
    prefix="/broker/ths",
    tags=["Broker"],
)
