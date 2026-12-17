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

from api import locked_stocks
from api.v1.endpoints import (
    acceptance,
    accumulation_monitor,
    agent,
    alerts,
    alphasift,
    analysis,
    auth,
    backtest_experiments,
    call_auction,
    candidate_pool,
    capital_accumulation,
    dashboard,
    decision_signals,
    dragon_catch,
    evaluation_metrics,
    global_strategy,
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
    news_link,
    notepad,
    notifications,
    platform_activity,
    platform_auth,
    platform_events,
    platform_favorites,
    platform_settings,
    platform_sync,
    platform_users,
    platform_watchlist,
    playbook,
    pool_analysis,
    portfolio,
    pre_market,
    prompts,
    recommendation,
    reconciliation,
    risk,
    robot,
    screening,
    short_term_review,
    sim,
    sim_execution,
    stock_categories,
    stocks,
    system_cache,
    system_config,
    system_tree,
    system_version,
    temp_holdings,
    tracked_prediction,
    trading_monitor,
    trend_eval,
    ui_text,
    unified_monitor,
    unified_watchlist,
    usage,
    value_assessment,
    watchlist,
    weather,
    weight_trend_logs,
    youzi,
)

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
    trading_monitor.router,
    prefix="/trading-monitor",
    tags=["Trading Monitor"],
)
router.include_router(
    capital_accumulation.router,
    prefix="/capital-accumulation",
    tags=["Capital Accumulation"],
)
router.include_router(
    accumulation_monitor.router,
    prefix="/accumulation-monitor",
    tags=["Accumulation Monitor"],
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
    global_strategy.router,
    prefix="/global-strategy",
    tags=["GlobalStrategy"]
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
    temp_holdings.router,
    prefix="/temp-holdings",
    tags=["Temp Holdings"],
)

router.include_router(
    candidate_pool.router,
    prefix="/candidate-pool",
    tags=["Candidate Pool"],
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

# 统一门面：旧 watchlist/monitor 路由保留，新入口按 scope/domain 收敛。
router.include_router(
    unified_watchlist.router,
    prefix="/watchlists",
    tags=["Unified Watchlist"],
)

router.include_router(
    unified_monitor.router,
    prefix="/monitor",
    tags=["Unified Monitor"],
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

