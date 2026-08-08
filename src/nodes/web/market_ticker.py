import asyncio
import logging

from src.nodes.web.websocket import manager
from src.services.kline_service import get_multi_realtime_quotes, is_trading_time

logger = logging.getLogger(__name__)

# 交易时段高频推送间隔（秒），非交易时段低频兜底
TRADING_PUSH_INTERVAL = 5
IDLE_PUSH_INTERVAL = 30


async def market_ticker_loop():
    """后台任务：定时拉取被订阅股票的实时行情并推送。

    交易时段每 5s 推送一次，非交易时段每 30s 兜底一次；
    服务层自带 10s TTL 缓存，避免高频轮询重复请求外部数据源。
    """
    logger.info("Market Ticker started.")
    while True:
        try:
            subscribed_stocks = manager.get_all_subscribed_stocks()
            if subscribed_stocks:
                # 获取实时行情
                codes = list(subscribed_stocks)
                # 使用 run_in_threadpool 避免阻塞异步循环
                from starlette.concurrency import run_in_threadpool

                quotes = await run_in_threadpool(get_multi_realtime_quotes, codes)

                if quotes:
                    # 分发给订阅者
                    for code, quote in quotes.items():
                        await manager.broadcast_stock_quote(code, quote.model_dump())

            interval = TRADING_PUSH_INTERVAL if is_trading_time() else IDLE_PUSH_INTERVAL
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
