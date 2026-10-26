# -*- coding: utf-8 -*-
"""
===================================
K 线 / 实时行情服务层
===================================

职责：
1. fetch_realtime_quote      - 单只实时行情（DataFetcherManager + 10s TTL 缓存）
2. get_multi_realtime_quotes - 批量实时行情（线程池并发，供 WebSocket 行情推送循环复用）

设计说明：
- 行情映射逻辑与 api/v1/endpoints/kline.py 保持一致（复用 DataFetcherManager 故障切换链）
- 服务层自带短 TTL 缓存，避免 WS 推送循环高频调用时重复请求外部数据源
"""

import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Event, RLock, Semaphore
from typing import Any, Dict, List, Optional, Tuple

try:
    import zoneinfo

    _SHANGHAI_TZ = zoneinfo.ZoneInfo("Asia/Shanghai")
except ImportError:  # pragma: no cover - 老版本 Python 兜底
    try:
        import pytz as _pytz

        _SHANGHAI_TZ = _pytz.timezone("Asia/Shanghai")  # type: ignore[assignment]
    except ImportError:
        _SHANGHAI_TZ = None  # type: ignore[assignment]

from api.v1.schemas.kline import RealtimeQuote

logger = logging.getLogger(__name__)

# 实时行情短 TTL 缓存（与端点历史 TTL 保持一致）
_REALTIME_CACHE_TTL = 10.0
# 休市快照 TTL：非交易时段（盘后 / 非交易日）行情不再变化，仍按 10s 过期会让
# 每个面板的兜底轮询都重新打一遍上游——2026-10-25 夜间实测 3 分钟内 124 次
# `/realtime/quotes`、单次 2~3s，把 2 核机器压到 40%+ CPU。盘前（9:00-9:30）
# 与午间休市不延长，避免集合竞价/开盘瞬间拿到旧价。
_REALTIME_IDLE_CACHE_TTL = float(os.getenv("REALTIME_IDLE_CACHE_TTL", "120") or 120)
_IDLE_MARKET_PHASES = {"postmarket", "non_trading"}
_MAX_WORKERS = 100
_MAX_CACHE_SIZE = 1000  # 最大缓存条目数

_realtime_cache: Dict[str, Tuple[float, RealtimeQuote]] = {}
_realtime_cache_lock = RLock()

# 单飞（single-flight）：同一只股票被并发请求时，只让第一个去取上游，
# 其余请求等它写进缓存后直接复用。首屏十几张卡片常常同时请求同一批 code，
# 之前每个请求都各打一次上游（单次 7~15s），直接把这部分重复流量放大十几倍。
_realtime_inflight: Dict[str, Event] = {}
_realtime_inflight_guard = RLock()


def _finish_realtime_flight(key: str) -> None:
    """唤醒等待同一 key 的请求（无论成功失败都要调用，避免等待方白等）。"""
    with _realtime_inflight_guard:
        event = _realtime_inflight.pop(key, None)
    if event is not None:
        event.set()


# 上游并发闸门：行情源对并发比较敏感，同时打太多反而整体变慢。
# 默认 8 个槽位，可用 REALTIME_UPSTREAM_CONCURRENCY 覆盖。
_REALTIME_UPSTREAM_CONCURRENCY = max(
    1, int(os.getenv("REALTIME_UPSTREAM_CONCURRENCY", "8") or 8)
)
_realtime_upstream_gate = Semaphore(_REALTIME_UPSTREAM_CONCURRENCY)

# ── 实时行情 → 共享股票池 的回填节流 ─────────────────────────────────────────
# 为什么需要它：WS 行情循环在交易时段每 5s 拉一轮，`fetch_realtime_quote` 每命中一次
# 就开一个 daemon 线程去 upsert 股票池 —— 23 只盯盘股就是每轮 23 个线程 + 23 次
# Mongo 写；池子是跨模块共享的**快照**（行情本身还有 10s TTL 缓存），5s 粒度的回填
# 纯属浪费。2026-10-16 现场：进程内 280+ 线程里大量短命的
# `pool-realtime-backfill`，盘中 CPU 长期 0.6~1.4 核（2 vCPU 机器）。
# 规则：同一只股票在窗口内只回填一次；窗口内即便行情更新也不再回填。
_POOL_BACKFILL_MIN_INTERVAL_S = float(os.getenv("POOL_BACKFILL_MIN_INTERVAL_S", "30") or 30)
_pool_backfill_last: Dict[str, float] = {}
_pool_backfill_lock = RLock()


def _should_backfill_stock_pool(code: str, now_monotonic: Optional[float] = None) -> bool:
    """是否该把这次行情快照回填进共享股票池（同只股票在节流窗口内只放行一次）。"""
    if _POOL_BACKFILL_MIN_INTERVAL_S <= 0:
        return True
    now = time.monotonic() if now_monotonic is None else now_monotonic
    with _pool_backfill_lock:
        last = _pool_backfill_last.get(code)
        if last is not None and now - last < _POOL_BACKFILL_MIN_INTERVAL_S:
            return False
        _pool_backfill_last[code] = now
        if len(_pool_backfill_last) > _MAX_CACHE_SIZE * 2:
            # 与行情缓存同样的思路：超限时丢掉最早的一批，避免冷门代码长期驻留
            for stale_key in list(_pool_backfill_last.keys())[: _MAX_CACHE_SIZE // 2]:
                _pool_backfill_last.pop(stale_key, None)
        return True


_global_executor: Optional[ThreadPoolExecutor] = None
_executor_lock = RLock()


def _get_executor() -> ThreadPoolExecutor:
    """获取全局共享的实时行情专用线程池。"""
    global _global_executor
    if _global_executor is None:
        with _executor_lock:
            if _global_executor is None:
                _global_executor = ThreadPoolExecutor(
                    max_workers=_MAX_WORKERS,
                    thread_name_prefix="KlineRealtime"
                )
    return _global_executor


def market_phase_snapshot(code: str) -> Dict[str, Any]:
    """给**公共池写入方**用的 (market_phase, trade_date, is_trading)：口径与 K 线/行情接口完全一致。

    为什么需要它：池内行情被「秒回」时，读者要判断「这份数据是否已收盘（可放宽时效）」，
    依据就是 payload 里的 ``market_phase``。而此前只有实时回填写了它，
    ``pool_analyze_batch --quote-only`` 与单只行情回填都只写了价量字段 →
    线上抽样 400 行里有 238 行没有 phase，收盘后也享受不到放宽窗口（2026-10-16 复核）。
    写入方统一走这里，读者就能一律按同一口径判断。
    """
    try:
        phase, is_trading = _get_market_phase(code)
    except Exception:  # noqa: BLE001 - 阶段判断失败按未知处理（读者会从严）
        phase, is_trading = "unknown", False
    return {"market_phase": phase, "trade_date": _get_trade_date(), "is_trading": bool(is_trading)}


def _get_trade_date() -> str:
    """返回上海时区最近交易日 YYYY-MM-DD。

    规则：周一至周五取当天；周末回退到最近周五（法定节假日按常规交易日近似处理，
    开市状态由 market_phase 精确表达）。
    """
    if _SHANGHAI_TZ is not None:
        now = datetime.now(_SHANGHAI_TZ)
    else:
        now = datetime.now()
    while now.weekday() >= 5:
        now -= timedelta(days=1)
    return now.strftime("%Y-%m-%d")


def _get_market_phase(code: str) -> Tuple[str, bool]:
    """简化版市场阶段判断，强制使用上海时区避免服务器时区差异导致误判。"""
    try:
        from src.market_phase_summary import extract_market_phase_summary

        summary = extract_market_phase_summary(code)
        if summary:
            phase = getattr(summary, "phase", "unknown")
            is_trading = phase == "intraday"
            return str(phase), is_trading
    except Exception:
        pass

    if _SHANGHAI_TZ is not None:
        now = datetime.now(_SHANGHAI_TZ)
    else:
        now = datetime.now()
    hour_min = now.hour * 60 + now.minute
    weekday = now.weekday()

    if weekday >= 5:  # 周末
        return "non_trading", False
    # A 股交易时间
    if 9 * 60 + 30 <= hour_min < 11 * 60 + 30:
        return "intraday", True
    if 13 * 60 <= hour_min < 15 * 60:
        return "intraday", True
    if 9 * 60 <= hour_min < 9 * 60 + 30:
        return "premarket", False
    # 午间休市（11:30-13:00）：此前落到 postmarket，于是「动态预估收盘」把它当成已收盘、
    # 直接把上午 11:30 的价当成当日收盘价（2026-10-16 11:47 实测）；四价预测里的收盘因此说假话。
    # 用仓库既有的 lunch_break 阶段（前端标签、INTRADAY_MARKET_PHASES 都已支持），不从卡片端猜时钟。
    if 11 * 60 + 30 <= hour_min < 13 * 60:
        return "lunch_break", False
    return "postmarket", False


def _pooled_quote(code: str) -> Optional[RealtimeQuote]:
    """池内有**新鲜**行情时直接映射成 API 行情；池不可用/过期/异常一律返回 None（fail-open）。"""
    # 只读、不建表：任何访客最近取过的票都能在微秒级给出行情，跳过慢的多源回落。
    try:
        from src.services import stock_pool as _pool_read

        _pooled = _pool_read.get_stock_readonly(code)
        if _pooled:
            _payload = _pooled.get("payload") or {}
            _stamp = _pooled.get("data_ts") or _pooled.get("updated_at")
            # 池内有**两族**payload 形状（price / current_price），这里统一用访问器都认，
            # 否则只有 realtime_quote 那一族能命中、pool_batch 那族被白白跳过（全链路盘查 2026-10-16）。
            _pooled_price = _pool_read.pooled_price(_payload)
            # 新鲜度口径收在 stock_pool.pooled_quote_usable（盘中 180s / 收盘后 12h，可配），
            # 与单只行情端点共用同一套判定，避免两处窗口各写各的。
            _pooled_ok, _pooled_age = _pool_read.pooled_quote_usable(_payload, _stamp)
            if _stamp and _pooled_price is not None and _pooled_ok:
                from api.v1.schemas.kline import RealtimeQuote as _RQ

                # 数据源标记：优先用 payload 里的**行情来源**（tencent/em…），
                # 前缀 `pool:` 让人一眼看出这次是吃池子（命中率核验用）；池的 source 列是写入方，不冒充行情源。
                _provider = _payload.get("data_source")
                return _RQ(
                    stock_code=_pooled.get("code") or code,
                    stock_name=_pooled.get("name") or _payload.get("stock_name"),
                    price=_pooled_price,
                    open=_payload.get("open"),
                    high=_payload.get("high"),
                    low=_payload.get("low"),
                    prev_close=_payload.get("prev_close"),
                    change=_payload.get("change"),
                    change_pct=_pool_read.pooled_change_pct(_payload),
                    volume=_payload.get("volume"),
                    amount=_payload.get("amount"),
                    # ↓ 必填/对齐字段：`updated_at` 是 RealtimeQuote 的**必填**项，
                    # 此前这条池优先分支没传它 → 每次都在外层 except 里被静默吞掉、
                    # 白白回落抓上游（2026-10-16 全链路盘查发现的「秒回从未生效」根因）。
                    updated_at=str(_stamp),
                    market_phase=_payload.get("market_phase"),
                    trade_date=_payload.get("trade_date"),
                    turnover_rate=_payload.get("turnover_rate"),
                    volume_ratio=_payload.get("volume_ratio"),
                    data_source=("pool:" + str(_provider)) if _provider else "pool",
                )
    except Exception as exc:  # noqa: BLE001 - fall through to the normal upstream path
        # 用 warning 而不是 debug：这条池优先捷径曾在「必填字段漏传」时被静默吞掉、
        # 表面上只是「点击个股变慢」（2026-10-16 全链路盘查），静默失败必须能在日志里看见。
        logger.warning("[pool] 池优先读取失败，回落到上游取数 %s: %s", code, exc)
    return None


def _build_quote(code: str, unified_quote: Any) -> RealtimeQuote:
    """将 UnifiedRealtimeQuote 映射为 API RealtimeQuote（与端点逻辑一致）。

    **池优先只在上游行情缺席时生效**（`unified_quote is None`）。

    为什么不能无条件池优先（2026-10-16 复核）：这条映射是被 `fetch_realtime_quote`
    在**上游已经取完之后**调用的 —— 此时池里的行最多只能让展示值变旧，一分上游成本也省不掉。
    实测链路是「批量/WS 每 10s 打一次上游 → 再被池里最多 N 秒前的价盖掉」，在池窗口放宽到
    180s 之后，个股栏与 WS 推送会用最多 3 分钟前的价盖掉刚取回来的新价。
    真正能省成本的池优先在**取数之前**（见 `api/v1/endpoints/stocks.py` 的单只行情端点，
    以及本文件的 `_pooled_quote` 单独入口）——那里命中一次就少打一次上游。
    """
    if unified_quote is None:
        pooled = _pooled_quote(code)
        if pooled is not None:
            return pooled

    updated_at = datetime.now().isoformat()
    market_phase, is_trading = _get_market_phase(code)
    return RealtimeQuote(
        trade_date=_get_trade_date(),
        stock_code=code,
        stock_name=getattr(unified_quote, "name", None),
        price=getattr(unified_quote, "price", None),
        open=getattr(unified_quote, "open_price", None),
        high=getattr(unified_quote, "high", None),
        low=getattr(unified_quote, "low", None),
        prev_close=getattr(unified_quote, "pre_close", None),
        change=getattr(unified_quote, "change_amount", None),
        change_pct=getattr(unified_quote, "change_pct", None),
        volume=getattr(unified_quote, "volume", None),
        amount=getattr(unified_quote, "amount", None),
        turnover_rate=getattr(unified_quote, "turnover_rate", None),
        volume_ratio=getattr(unified_quote, "volume_ratio", None),
        market_phase=market_phase,
        is_trading=is_trading,
        updated_at=updated_at,
        data_source=(
            unified_quote.source.value
            if hasattr(unified_quote, "source") and hasattr(unified_quote.source, "value")
            else str(unified_quote.source)
        ),
    )


def fetch_realtime_quote(code: str, *, force: bool = False) -> RealtimeQuote:
    """获取单只实时行情（带 10s TTL 缓存）。

    数据源全部失败时返回空行情占位（data_source="unavailable"），不抛异常。
    """
    from data_provider.base import canonical_stock_code

    code = canonical_stock_code(code)

    cache_key = f"realtime:{code}"
    if not force:
        with _realtime_cache_lock:
            cached = _realtime_cache.get(cache_key)
        if cached is not None:
            age = time.monotonic() - cached[0]
            if age < _REALTIME_CACHE_TTL:
                return cached[1]
            # 休市快照：盘后/非交易日的价不再变化，只在明显休市阶段放宽 TTL
            if age < _REALTIME_IDLE_CACHE_TTL and not getattr(cached[1], "is_trading", False):
                if _get_market_phase(code)[0] in _IDLE_MARKET_PHASES:
                    return cached[1]

        # 单飞：已有请求在取同一只票时，等它把结果写进缓存（最多 25s）
        with _realtime_inflight_guard:
            flight = _realtime_inflight.get(cache_key)
            is_leader = flight is None
            if is_leader:
                flight = Event()
                _realtime_inflight[cache_key] = flight
        if not is_leader:
            flight.wait(timeout=25)
            with _realtime_cache_lock:
                delivered = _realtime_cache.get(cache_key)
            if delivered is not None:
                return delivered[1]
            # 等待超时且对方没落缓存：降级为自己去取一次

    updated_at = datetime.now().isoformat()
    market_phase, is_trading = _get_market_phase(code)

    quote: Optional[RealtimeQuote] = None
    mgr = None
    try:
        from data_provider.base import DataFetcherManager

        mgr = DataFetcherManager()
        # 全局闸门：限制同时打上游的行情请求数，避免首屏并发把数据源打到限流
        with _realtime_upstream_gate:
            unified_quote = mgr.get_realtime_quote(code)
        if unified_quote is not None:
            quote = _build_quote(code, unified_quote)
    except Exception as exc:
        logger.warning("[Realtime] DataFetcherManager 获取行情失败 %s: %s", code, exc)
    finally:
        # 显式释放 manager 持有的有状态连接（如 TickFlow），
        # 不再依赖 __del__ / GC 时机，避免长连接 CLOSE_WAIT 累积。
        if mgr is not None:
            try:
                mgr.close()
            except Exception:
                pass

    if quote is None:
        # 上游超时/失败时优先回退到上一次的缓存（哪怕已过期），
        # 比直接返回空行情对首屏体验更友好
        stale = _realtime_cache.get(cache_key)
        if stale is not None:
            _finish_realtime_flight(cache_key)
            return stale[1]
        quote = RealtimeQuote(
            stock_code=code,
            price=None,
            market_phase=market_phase,
            is_trading=is_trading,
            trade_date=_get_trade_date(),
            updated_at=updated_at,
            data_source="unavailable",
        )

    with _realtime_cache_lock:
        _realtime_cache[cache_key] = (time.monotonic(), quote)
        # 控制缓存上限，防止长期驻留的冷门代码挤占内存
        if len(_realtime_cache) > _MAX_CACHE_SIZE:
            # 简单截断：清除最早加入的 20%
            keys_to_remove = list(_realtime_cache.keys())[: _MAX_CACHE_SIZE // 5]
            for k in keys_to_remove:
                _realtime_cache.pop(k, None)
    # 唤醒等待同一只股票的其它请求
    _finish_realtime_flight(cache_key)
    # ???????????????????????????UI ??????????
    # ????????????????????????????? fallback?
    try:
        import threading as _threading

        from src.services import stock_pool as _pool_write

        _snapshot = quote.model_dump() if hasattr(quote, "model_dump") else None
        if _snapshot and _snapshot.get("price") is not None and _should_backfill_stock_pool(code):
            def _pool_backfill() -> None:
                try:
                    _pool_write.upsert_stock(
                        code,
                        name=_snapshot.get("stockName") or _snapshot.get("stock_name"),
                        payload=_snapshot,
                        data_ts=_snapshot.get("updated_at"),
                        source="realtime_quote",
                    )
                except Exception:  # noqa: BLE001
                    pass

            _threading.Thread(target=_pool_backfill, name="pool-realtime-backfill", daemon=True).start()
    except Exception:  # noqa: BLE001 - backfill must not affect the quote
        pass

    return quote


def get_multi_realtime_quotes(
    codes: List[str],
    *,
    force: bool = False,
) -> Dict[str, RealtimeQuote]:
    """批量获取实时行情，返回 {代码: RealtimeQuote}（并发 max_workers=10）。

    供 WebSocket 行情推送循环（market_ticker）与批量接口复用；单只失败不影响其他。
    """
    if not codes:
        return {}

    def fetch_one(code: str):
        try:
            return code, fetch_realtime_quote(code, force=force)
        except Exception as exc:  # noqa: BLE001 - 批量场景单只失败需隔离
            logger.warning("[Realtime] batch fetch error for %s: %s", code, exc)
            return code, None

    results: Dict[str, RealtimeQuote] = {}
    executor = _get_executor()
    for code, quote in executor.map(fetch_one, codes):
        if quote is not None:
            results[code] = quote
    return results


def is_trading_time() -> bool:
    """当前是否为 A 股交易时段（用于行情推送频率调节）。"""
    return _get_market_phase("000001")[1]
