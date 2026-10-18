import asyncio
import logging

from src.nodes.web.websocket import manager
from src.services.kline_service import get_multi_realtime_quotes, is_trading_time

logger = logging.getLogger(__name__)

# 交易时段高频推送间隔（秒），非交易时段低频兜底
TRADING_PUSH_INTERVAL = 5
IDLE_PUSH_INTERVAL = 30
# 当前浏览的个股最多 3 只时，走 500ms 快通道；少量订阅不会压垮上游。
FAST_PUSH_INTERVAL = 0.5
FAST_MAX_SUBSCRIPTIONS = 3
MEDIUM_PUSH_INTERVAL = 1.0
MEDIUM_MAX_SUBSCRIPTIONS = 20


def select_push_interval(subscription_count: int, trading: bool) -> tuple[float, bool]:
    """Return (interval_seconds, bypass_quote_cache)."""
    if not trading:
        return IDLE_PUSH_INTERVAL, False
    if subscription_count <= FAST_MAX_SUBSCRIPTIONS:
        return FAST_PUSH_INTERVAL, True
    if subscription_count <= MEDIUM_MAX_SUBSCRIPTIONS:
        return MEDIUM_PUSH_INTERVAL, True
    return TRADING_PUSH_INTERVAL, False


async def market_ticker_loop():
    """后台任务：定时拉取被订阅股票的实时行情并推送。

    交易时段每 5s 推送一次，非交易时段每 30s 兜底一次；
    服务层自带 10s TTL 缓存，避免高频轮询重复请求外部数据源。
    """
    logger.info("Market Ticker started.")
    while True:
        try:
            subscribed_stocks = manager.get_all_subscribed_stocks()
            interval, force = select_push_interval(0, False)
            if subscribed_stocks:
                # 获取实时行情
                codes = list(subscribed_stocks)
                interval, force = select_push_interval(len(codes), is_trading_time())
                # 使用 run_in_threadpool 避免阻塞异步循环
                from starlette.concurrency import run_in_threadpool

                quotes = await run_in_threadpool(
                    get_multi_realtime_quotes,
                    codes,
                    force=force,
                )

                if quotes:
                    # 分发给订阅者
                    for code, quote in quotes.items():
                        await manager.broadcast_stock_quote(code, quote.model_dump())

            await asyncio.sleep(interval)
        except asyncio.CancelledError:
            logger.info("Market Ticker cancelled.")
            break
        except Exception as e:
            logger.error(f"Error in market ticker loop: {e}", exc_info=True)
            await asyncio.sleep(IDLE_PUSH_INTERVAL)


def start_market_ticker():
    """启动 Market Ticker 后台任务（供旧式入口调用）"""
    loop = asyncio.get_event_loop()
    loop.create_task(market_ticker_loop())
