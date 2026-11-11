# -*- coding: utf-8 -*-
"""
===================================
API v1 路由聚合
===================================

职责：
1. 聚合 v1 版本的所有 endpoint 路由
2. 统一添加 /api/v1 前缀
"""

from fastapi import APIRouter, Depends

from api import locked_stocks
from api.v1.endpoints import (
    acceptance,
    agent,
    alerts,
    alphasift,
    analysis,
    auth,
    backtest_experiments,
    call_auction,
    crawler,
    dashboard,
    decision_signals,
    dragon_catch,
    evaluation_metrics,
    grid,
    health,
    history,
    internal_stock_members,
    intraday,
    jiayi_score,
    kline,
    kronos_ledger,
    market_quant,
    market_review,
    market_watch,
    monitor_agents,
    new_stocks,
    news,
    news_capture,
    news_link,
    notepad,
    notifications,
    platform_activity,
    platform_auth,
    platform_backtests,
    platform_brokers,
    platform_credentials,
    platform_events,
    platform_favorites,
    platform_fundamentals,
    platform_instruments,
    platform_market_data,
    platform_orders,
    platform_runtime,
    platform_settings,
    platform_strategies,
    platform_sync,
    platform_universes,
    platform_users,
    platform_watchlist,
    playbook,
    pool_analysis,
    portfolio,
    portfolio_exposure,
    pre_market,
    prompts,
    recommendation,
    reconciliation,
    risk,
    robot,
    sanctum_hub,
    sanctum_seat,
    sanctum_workbench,
    screening,
    shadow_trading,
    short_term_review,
    sim,
    sim_execution,
    stock_categories,
    stocks,
    system_cache,
    system_config,
    system_tree,
    system_version,
    tracked_prediction,
    trend_eval,
    ui_text,
    usage,
    value_assessment,
    watchlist,
    weather,
    weight_trend_logs,
    youzi,
)
from src.services.sanctum_service import _require_sanctum_enabled as _sanctum_gate

# 创建 v1 版本主路由。
# /api/v1 前缀在 api.app 挂载，避免新版 FastAPI 误判子路由 "" 为 empty path。
router = APIRouter()

router.include_router(
    stock_categories.router,
    prefix="/stock-categories",
    tags=["Stock Categories"],
)

router.include_router(
    platform_activity.router,
    prefix="/platform/activity",
    tags=["Platform Activity"],
)

router.include_router(
    platform_events.router,
    prefix="/platform/events",
    tags=["Platform Events"],
)

router.include_router(
    pool_analysis.router,
    prefix="/pool",
    tags=["Pool Analysis"],
)

router.include_router(
    platform_favorites.router,
    prefix="/platform/favorites",
    tags=["Platform Favorites"],
)

router.include_router(
    news_capture.router,
    prefix="/news-capture",
    tags=["News Capture"],
)

router.include_router(
    crawler.router,
    prefix="/crawler",
    tags=["Crawler"],
)

router.include_router(
    dashboard.router,
    prefix="/dashboard",
    tags=["Agent Dashboard"],
)

router.include_router(
    monitor_agents.router,
    prefix="/monitor-agents",
    tags=["Monitor Agents"],
)

router.include_router(
    acceptance.router,
    prefix="/acceptance",
    tags=["Module Acceptance"],
)

router.include_router(
    notepad.router,
    prefix="/notepad",
    tags=["Notepad"],
)

router.include_router(
    platform_settings.router,
    prefix="/platform/settings",
    tags=["Platform Settings"],
)

router.include_router(
    platform_auth.router,
    prefix="/platform/auth",
    tags=["Platform Auth"],
)

router.include_router(
    platform_users.router,
    prefix="/platform/users",
    tags=["Platform Users"],
)

router.include_router(
    internal_stock_members.router,
    prefix="/internal",
    tags=["Internal Stock Members"],
)


router.include_router(
    platform_sync.router,
    prefix="/platform/sync",
    tags=["Platform Sync"],
)

router.include_router(
    platform_watchlist.router,
    prefix="/platform/watchlist",
    tags=["Platform Watchlist"],
)

router.include_router(
    platform_instruments.router,
    prefix="/platform/instruments",
    tags=["Platform Instruments"],
)

router.include_router(
    platform_market_data.router,
    prefix="/platform/market-data",
    tags=["Platform Market Data"],
)

router.include_router(
    platform_fundamentals.router,
    prefix="/platform/fundamentals",
    tags=["Platform Fundamentals"],
)

router.include_router(
    platform_credentials.router,
    prefix="/platform/broker-credentials",
    tags=["Platform Broker Credentials"],
)

router.include_router(
    platform_brokers.router,
    prefix="/platform/brokers",
    tags=["Platform Brokers"],
)

router.include_router(
    platform_strategies.router,
    prefix="/platform/strategies",
    tags=["Platform Strategies"],
)

router.include_router(
    platform_universes.router,
    prefix="/platform/universes",
    tags=["Platform Universes"],
)

router.include_router(
    platform_orders.router,
    prefix="/platform/orders",
    tags=["Platform Orders"],
)

router.include_router(
    platform_backtests.router,
    prefix="/platform/backtests",
    tags=["Platform Backtests"],
)

router.include_router(
    platform_runtime.router,
    prefix="/platform/runtime",
    tags=["Platform Runtime"],
)

router.include_router(
    sim.router,
    prefix="/sim",
    tags=["Sim Trading"],
)

router.include_router(
    sim_execution.router,
    prefix="/sim",
    tags=["Sim Trading"],
)

router.include_router(
    auth.router,
    prefix="/auth",
    tags=["Auth"]
)

router.include_router(
    backtest_experiments.router,
    tags=["量化回测实验"],
)

router.include_router(
    weather.router, prefix="/weather", tags=["weather"]
)
router.include_router(
    system_cache.router, prefix="/system/cache", tags=["System-Cache"]
)
router.include_router(
    system_version.router, prefix="/system/version", tags=["System"]
)

router.include_router(
    system_tree.router, prefix="/system/tree", tags=["System"]
)
router.include_router(
    evaluation_metrics.router, prefix="/evaluation", tags=["Evaluation"]
)
router.include_router(
    playbook.router,
    tags=["操盘作战指引 (Playbook)"],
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
    market_quant.router,
    prefix="/market-quant",
    tags=["Market Quant"],
)
router.include_router(
    youzi.router,
    prefix="/youzi",
    tags=["Youzi"],
)
router.include_router(
    short_term_review.router,
    prefix="/short-term-review",
    tags=["Short Term Review"],
)
router.include_router(
    jiayi_score.router,
    prefix="/jiayi-score",
    tags=["Jiayi Score"],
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
    kronos_ledger.router,
    prefix="/kronos",
    tags=["Kronos Ledger"]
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
    intraday.router,
    prefix="/intraday",
    tags=["Intraday Quant"],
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
    risk.router,
    tags=["Risk"],
)

router.include_router(
    shadow_trading.router,
    prefix="/shadow-trading",
    tags=["Shadow Trading"],
)

router.include_router(
    portfolio_exposure.router,
    prefix="/portfolio-exposure",
    tags=["Portfolio Exposure"],
)

router.include_router(
    recommendation.router,
    prefix="/recommendation",
    tags=["Recommendation"],
)

router.include_router(
    robot.router,
    prefix="/robot",
    tags=["Robot"],
)

router.include_router(
    grid.router,
    tags=["Grid & Unwinding"],
)

router.include_router(
    call_auction.router,
    tags=["Call Auction"],
)

router.include_router(
    dragon_catch.router,
    tags=["Dragon Catch"],
)

router.include_router(
    weight_trend_logs.router,
    tags=["Weight Trend Logs"],
)

router.include_router(
    reconciliation.router,
    prefix="/reconciliation",
    tags=["Reconciliation"],
)

router.include_router(
    new_stocks.router,
    prefix="/new-stocks",
    tags=["New Stocks"],
)

router.include_router(
    ui_text.router,
    prefix="/ui-text",
    tags=["UI Text"],
)

router.include_router(
    prompts.router,
    prefix="/prompts",
    tags=["Prompts"],
)

# ---------------------------------------------------------------
# 静研堂 (Sanctum) —— 股民投研静室
# ---------------------------------------------------------------
# 通过 SANCTUM_ENABLED 统一门控：关闭时所有 /sanctum/* 返回 503
router.include_router(
    sanctum_seat.router,
    prefix="/sanctum/seats",
    tags=["Sanctum · 空间预约"],
    dependencies=[Depends(_sanctum_gate)],
)
router.include_router(
    sanctum_workbench.router,
    prefix="/sanctum/workbench",
    tags=["Sanctum · 投研工作台"],
    dependencies=[Depends(_sanctum_gate)],
)
router.include_router(
    sanctum_hub.router,
    prefix="/sanctum/hub",
    tags=["Sanctum · 在线交流"],
    dependencies=[Depends(_sanctum_gate)],
)
