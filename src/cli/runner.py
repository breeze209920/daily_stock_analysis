import logging

logger = logging.getLogger(__name__)

def run_backtest_mode(args) -> int:
    logger.info("模式: 回测")
    from src.services.backtest_service import BacktestService

    service = BacktestService()
    stats = service.run_backtest(
        code=getattr(args, 'backtest_code', None),
        force=getattr(args, 'backtest_force', False),
        eval_window_days=getattr(args, 'backtest_days', None),
    )
    logger.info(
        f"回测完成: processed={stats.get('processed')} saved={stats.get('saved')} "
        f"completed={stats.get('completed')} insufficient={stats.get('insufficient')} errors={stats.get('errors')}"
    )
    return 0

def run_market_review_mode(config, args, run_market_review_with_shared_lock) -> int:
    from src.core.market_review import run_market_review
    from src.core.market_review_runtime import build_market_review_runtime

    effective_region = None
    if not getattr(args, 'force_run', False) and getattr(config, 'trading_day_check_enabled', True):
        from src.core.trading_calendar import compute_effective_region as _compute_region
        from src.core.trading_calendar import get_open_markets_today
        open_markets = get_open_markets_today()
        effective_region = _compute_region(
            getattr(config, 'market_review_region', 'cn') or 'cn', open_markets
        )
        if effective_region == '':
            logger.info("今日大盘复盘相关市场均为非交易日，跳过执行。可使用 --force-run 强制执行。")
            return 0

    logger.info("模式: 仅大盘复盘")
    notifier, analyzer, search_service = build_market_review_runtime(config)

    run_market_review_with_shared_lock(
        config,
        run_market_review,
        notifier=notifier,
        analyzer=analyzer,
        search_service=search_service,
        send_notification=not args.no_notify,
        override_region=effective_region,
        trigger_source="cli",
    )
    return 0
