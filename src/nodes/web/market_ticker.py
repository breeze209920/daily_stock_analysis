import asyncio
import logging

from src.nodes.web.websocket import manager
from src.services.kline_service import (
    get_multi_realtime_quotes,
    is_quote_active_time,
    is_trading_time,
)

logger = logging.getLogger(__name__)

# 后台 ticker 任务强引用集：asyncio 只持弱引用，不持会被 GC；done 时释放
_BG_TASKS: set = set()

# 交易时段高频推送间隔（秒），非交易时段低频兜底
TRADING_PUSH_INTERVAL = 5
IDLE_PUSH_INTERVAL = 30
# 当前浏览的个股最多 3 只时，走 500ms 快通道；少量订阅不会压垮上游。
FAST_PUSH_INTERVAL = 0.5
FAST_MAX_SUBSCRIPTIONS = 3
MEDIUM_PUSH_INTERVAL = 1.0
MEDIUM_MAX_SUBSCRIPTIONS = 20
# 中控台聚焦个股的节拍：上游行情源本身约 2~3s 才刷新一次，
# 1s 已快于数据源，再压缩到 0.5s 只会把上游请求与日志翻倍，肉眼无差别。
FOCUS_PUSH_INTERVAL = 1.0


def select_push_interval(subscription_count: int, trading: bool) -> tuple[float, bool]:
    """Return (interval_seconds, bypass_quote_cache)."""
    if not trading:
        return IDLE_PUSH_INTERVAL, False
    if subscription_count <= FAST_MAX_SUBSCRIPTIONS:
        return FAST_PUSH_INTERVAL, True
    if subscription_count <= MEDIUM_MAX_SUBSCRIPTIONS:
        return MEDIUM_PUSH_INTERVAL, True
    return TRADING_PUSH_INTERVAL, False


async def _push_quotes(codes: list[str], force: bool) -> None:
    """拉取一批行情并广播给各订阅者。"""
    from starlette.concurrency import run_in_threadpool

    if not codes:
        return
    quotes = await run_in_threadpool(get_multi_realtime_quotes, codes, force=force)
    for code, quote in quotes.items():
        await manager.broadcast_stock_quote(code, quote.model_dump())


async def _focus_ticker_loop():
    """聚焦股快通道：竞价 / 盘中每 ``FOCUS_PUSH_INTERVAL`` 推一次，绕过 10s 快照缓存。

    与全量轮询拆成两条独立循环，几百只盯盘股跑一轮（可能十几秒）时不阻塞
    中控台正在看的那只票；价格不再跳动的阶段（午间休市 / 盘后）自动停推。
    """
    while True:
        try:
            if is_quote_active_time():
                # 只推仍然有订阅的聚焦股：聚焦意图本身不建立订阅关系
                focus = manager.get_focus_stocks() & manager.get_all_subscribed_stocks()
                await _push_quotes(sorted(focus), force=True)
            await asyncio.sleep(FOCUS_PUSH_INTERVAL)
        except asyncio.CancelledError:
            logger.info("Market Ticker (focus) cancelled.")
            break
        except Exception as e:
            logger.error(f"Error in focus ticker loop: {e}", exc_info=True)
            await asyncio.sleep(TRADING_PUSH_INTERVAL)


async def _regular_ticker_loop():
    """全量订阅股的自适应节奏（≤3 只 0.5s / ≤20 只 1s / 更多 5s 并吃缓存）。

    聚焦股已由快通道负责，这里剔除它们，避免用 10s 快照缓存把新鲜单价覆盖掉。
    """
    while True:
        try:
            subscribed_stocks = manager.get_all_subscribed_stocks()
            focus = (
                manager.get_focus_stocks() & subscribed_stocks
                if is_quote_active_time()
                else set()
            )
            interval, force = IDLE_PUSH_INTERVAL, False
            if subscribed_stocks:
                interval, force = select_push_interval(
                    len(subscribed_stocks), is_trading_time()
                )
            await _push_quotes(sorted(subscribed_stocks - focus), force=force)
            await asyncio.sleep(interval)
        except asyncio.CancelledError:
            logger.info("Market Ticker (regular) cancelled.")
            break
        except Exception as e:
            logger.error(f"Error in market ticker loop: {e}", exc_info=True)
            await asyncio.sleep(IDLE_PUSH_INTERVAL)


async def market_ticker_loop():
    """后台任务入口：同时跑聚焦快通道与全量轮询。"""
    logger.info("Market Ticker started.")
    await asyncio.gather(_focus_ticker_loop(), _regular_ticker_loop())


def start_market_ticker():
    """启动 Market Ticker 后台任务（供旧式入口调用）"""
    loop = asyncio.get_event_loop()
    _bg = loop.create_task(market_ticker_loop())
    _BG_TASKS.add(_bg)
    _bg.add_done_callback(_BG_TASKS.discard)
