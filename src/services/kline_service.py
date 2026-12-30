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
import queue
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor
from concurrent.futures import wait as _wait_futures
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

from src.schemas.realtime_quote import RealtimeQuote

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

# 批量接口的**批次总 deadline**（秒）。100 只票共用一份预算，到点就带着已拿到的
# 部分结果返回（其余用旧缓存/占位补齐），不再让整批请求一路挂到前端或网关超时：
# 线上实测 11/4 批量行情有 135 次 ≥60s、15 次 ≥90s，全部是这种尾部阻塞。
# 可用 REALTIME_BATCH_DEADLINE_S 覆盖。
_REALTIME_BATCH_DEADLINE_S = float(os.getenv("REALTIME_BATCH_DEADLINE_S", "15") or 15)

# DataFetcherManager 复用池大小：此前批量接口对**每只票**都 `DataFetcherManager()`，
# 每个实例都会重建 ~10 个数据源对象 + 基本面适配器，100 只票 = 100 次构造，
# 是 2 核机器上批量请求的主要 CPU 开销。改为池内复用后只构造一次。
_REALTIME_MANAGER_POOL_SIZE = max(
    1, int(os.getenv("REALTIME_MANAGER_POOL_SIZE", "8") or 8)
)

# 单批次同时在跑的取数任务数：与 manager 池/上游闸门对齐，避免一次批量请求
# 把 100 个线程全打出去（线程本身也要争抢 GIL 和上游连接）。
_REALTIME_BATCH_MAX_INFLIGHT = max(
    1,
    int(
        os.getenv("REALTIME_BATCH_MAX_INFLIGHT", str(_REALTIME_MANAGER_POOL_SIZE))
        or _REALTIME_MANAGER_POOL_SIZE
    ),
)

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


# ── DataFetcherManager 复用池 ────────────────────────────────────────────────
# 池里的 manager 同一时刻只借给一个任务：manager 内部对每个 fetcher 实例加了
# RLock（见 data_provider.base._call_fetcher_method），共用**一个** manager 会把
# 全批次的取数串行化；复用**一组** manager 才能既省掉重复构造、又保留并发。
_realtime_manager_pool: "queue.LifoQueue[Any]" = queue.LifoQueue()
_realtime_manager_pool_lock = RLock()
_realtime_manager_created = 0


def _acquire_realtime_manager(deadline: Optional[float] = None) -> Optional[Any]:
    """从复用池借一个 DataFetcherManager；池满时最多等到 deadline，超时返回 None。"""
    global _realtime_manager_created
    with _realtime_manager_pool_lock:
        try:
            return _realtime_manager_pool.get_nowait()
        except queue.Empty:
            should_create = _realtime_manager_created < _REALTIME_MANAGER_POOL_SIZE
            if should_create:
                _realtime_manager_created += 1
    if should_create:
        try:
            from data_provider.base import DataFetcherManager

            return DataFetcherManager()
        except Exception:
            with _realtime_manager_pool_lock:
                _realtime_manager_created -= 1
            raise

    timeout: Optional[float] = None
    if deadline is not None:
        timeout = deadline - time.monotonic()
        if timeout <= 0:
            return None
    try:
        return _realtime_manager_pool.get(timeout=timeout)
    except queue.Empty:
        return None


def _release_realtime_manager(manager: Optional[Any]) -> None:
    """归还 manager（None 表示没借到，直接忽略）。"""
    if manager is not None:
        _realtime_manager_pool.put(manager)


def _unavailable_quote(code: str, cache_key: Optional[str] = None) -> RealtimeQuote:
    """降级行情：优先返回上一次的旧缓存（哪怕已过期），其次返回空行情占位。"""
    if cache_key:
        stale = _realtime_cache.get(cache_key)
        if stale is not None:
            return stale[1]
    market_phase, is_trading = _get_market_phase(code)
    return RealtimeQuote(
        stock_code=code,
        price=None,
        market_phase=market_phase,
        is_trading=is_trading,
        # 不可用占位不是行情快照：不得伪造今日归属日与 now 时间戳，
        # 否则下游新鲜度/对齐守卫会把它当「今日新鲜行情」（C-05）。
        trade_date=None,
        updated_at="",
        quote_date_source="unavailable",
        data_source="unavailable",
    )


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


def _now_shanghai() -> datetime:
    return datetime.now(_SHANGHAI_TZ) if _SHANGHAI_TZ is not None else datetime.now()


def _pre_open_now() -> bool:
    """是否处于当日 00:00~09:00（隔夜 / 开盘前，不可能有当日收盘价）。"""
    now = _now_shanghai()
    return now.weekday() < 5 and (now.hour * 60 + now.minute) < 9 * 60


def _parse_quote_datetime(value: Any) -> Optional[datetime]:
    """解析行情时间戳；裸时间按上海时区解释，带时区则换算到上海时区。"""
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value).strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=_SHANGHAI_TZ)
    return parsed.astimezone(_SHANGHAI_TZ) if _SHANGHAI_TZ is not None else parsed.replace(tzinfo=None)


def _snapshot_date_and_stamp(
    unified_quote: Any, market_phase: str,
) -> Tuple[str, str, Optional[str], str]:
    """解析快照的**真实归属交易日**与时间戳，返回 (trade_date, updated_at, provider_timestamp, source)。

    2026-12-30 盘前事故根因：旧实现无条件把 `trade_date=_get_trade_date()`、
    `updated_at=datetime.now()`，于是上游隔夜返回的 12-29 收盘快照被盖成 12-30 的
    「已收盘」实时行情，4 条 0930 动态四价台账把昨日 OHLC 当成今日终值。
    现在的优先级：
      1. 上游 provider_timestamp（真实行情时间）→ 归属日与时间都取上游；
      2. 盘中阶段 → 归属进行中的当日；
      3. 盘前/盘后/非交易日 → 交易日历的「最近已收盘交易日」。
    """
    provider = getattr(unified_quote, "provider_timestamp", None)
    provider_dt = _parse_quote_datetime(provider)
    if provider_dt is not None:
        stamp = provider_dt.replace(tzinfo=None).isoformat(timespec="seconds")
        return provider_dt.strftime("%Y-%m-%d"), stamp, str(provider), "provider_timestamp"

    fetched_dt = _parse_quote_datetime(getattr(unified_quote, "fetched_at", None))
    # 归属日按**快照产生时刻**推导，而不是当前时钟：凌晨取到的昨收快照，
    # 即便在收盘后才被回读，也必须归属上一交易日。
    ref = fetched_dt or _now_shanghai()
    stamp = ref.replace(tzinfo=None).isoformat(timespec="seconds")
    if market_phase in ("intraday", "lunch_break", "closing_auction"):
        return ref.strftime("%Y-%m-%d"), stamp, None, "intraday_clock"
    try:
        from src.core.trading_calendar import get_effective_trading_date

        effective = get_effective_trading_date("cn", current_time=ref)
        if effective is not None:
            return effective.isoformat(), stamp, None, "effective_trading_date"
    except Exception as exc:  # noqa: BLE001 - 交易日历异常时回退自然日
        logger.debug("[Realtime] 交易日历不可用，回退自然日: %s", exc)
    return _get_trade_date(), stamp, None, "clock"


def _get_market_phase(code: str) -> Tuple[str, bool]:
    """简化版市场阶段判断，强制使用上海时区避免服务器时区差异导致误判。"""
    try:
        from src.market_phase_summary import extract_market_phase_summary

        summary = extract_market_phase_summary(code)
        if summary:
            phase = str(getattr(summary, "phase", "unknown") or "unknown")
            # 缓存 summary 可能是昨日收盘时写的 postmarket；凌晨 00:00~09:00
            # 不可能产生当日收盘价，必须纠偏为 premarket，避免下游误判 day_closed。
            if phase == "postmarket" and _pre_open_now():
                return "premarket", False
            is_trading = phase == "intraday"
            return phase, is_trading
    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.debug("缓存清理失败（跳过）")
        pass

    now = _now_shanghai()
    hour_min = now.hour * 60 + now.minute
    weekday = now.weekday()

    if weekday >= 5:  # 周末
        return "non_trading", False
    # 隔夜 / 凌晨（00:00~09:00）：开盘前不可能有当日收盘价，上一交易日的收盘快照
    # 不能再落成 postmarket（2026-12-30 0930 错行根因之一）。
    if hour_min < 9 * 60:
        return "premarket", False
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
                from types import SimpleNamespace

                from src.schemas.realtime_quote import RealtimeQuote as _RQ

                # 池 payload 的 market_phase / trade_date 可能是写入时残留的昨夜值
                # （2026-12-30 盘前错日事故可经此分支复现，C-01）。归属日、时段与时间戳
                # 一律按当前时钟 + 交易日历重新推导，不直接透传 payload 里的旧标签。
                _phase, _is_trading = _get_market_phase(code)
                _date, _stamp_text, _provider_ts, _date_source = _snapshot_date_and_stamp(
                    SimpleNamespace(
                        provider_timestamp=_payload.get("provider_timestamp"),
                        fetched_at=_stamp,
                    ),
                    _phase,
                )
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
                    updated_at=_stamp_text,
                    market_phase=_phase,
                    is_trading=_is_trading,
                    trade_date=_date,
                    provider_timestamp=_provider_ts,
                    quote_date_source="pool:" + _date_source,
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

    market_phase, is_trading = _get_market_phase(code)
    trade_date, updated_at, provider_timestamp, date_source = _snapshot_date_and_stamp(
        unified_quote, market_phase)
    return RealtimeQuote(
        trade_date=trade_date,
        quote_date_source=date_source,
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
        provider_timestamp=provider_timestamp,
        data_source=(
            unified_quote.source.value
            if hasattr(unified_quote, "source") and hasattr(unified_quote.source, "value")
            else str(unified_quote.source)
        ),
    )


def _prefetch_realtime_quotes_batch(
    codes: List[str],
    *,
    deadline: float,
    force: bool = False,
) -> Dict[str, RealtimeQuote]:
    """A 股批量预取实时行情：一次多 symbol 请求替代逐只外呼。

    线上每只票单独打一次腾讯接口（0.2~0.5s/只），50 只票单次请求 5s+、每分钟
    700+ 次外呼，把一整核 CPU 打满。腾讯支持 `q=sh600519,sz000001` 多 symbol，
    这里先批量取一轮并按 ``{规范化代码: RealtimeQuote}`` 返回，同时写入缓存。

    失败或未覆盖（港股/美股等）的代码不会出现在返回值里，仍由原有逐只链路
    和降级占位兜底，因此不改变原有失败语义。
    """
    if not codes or (deadline is not None and time.monotonic() >= deadline):
        return {}

    canonical_codes: List[str] = []
    for raw_code in codes:
        try:
            from data_provider.base import canonical_stock_code

            canonical = canonical_stock_code(raw_code)
        except Exception:  # noqa: BLE001 - 规范化失败时按原样兜底
            canonical = raw_code
        if canonical and canonical not in canonical_codes:
            canonical_codes.append(canonical)

    if not force:
        now = time.monotonic()
        with _realtime_cache_lock:
            canonical_codes = [
                code
                for code in canonical_codes
                if (
                    (entry := _realtime_cache.get(f"realtime:{code}")) is None
                    or now - entry[0] >= _REALTIME_CACHE_TTL
                )
            ]
    if not canonical_codes:
        return {}

    mgr = _acquire_realtime_manager(deadline)
    if mgr is None:
        return {}
    try:
        # 不走 _realtime_upstream_gate：批量本身只有 1~2 次上游请求，
        # 但单次最长 3s，占住信号量会把逐只链路一起堵住。
        batch = mgr.get_realtime_quotes_batch(canonical_codes)
    except Exception as exc:  # noqa: BLE001 - 预取失败退回逐只链路
        logger.warning("[Realtime] 批量预取失败，回退逐只: %s", exc)
        batch = {}
    finally:
        _release_realtime_manager(mgr)

    if not isinstance(batch, dict):
        return {}

    quotes: Dict[str, RealtimeQuote] = {}
    now = time.monotonic()
    for canonical, unified in (batch or {}).items():
        try:
            quote = _build_quote(canonical, unified)
        except Exception as exc:  # noqa: BLE001 - 单只映射失败不影响其余
            logger.warning("[Realtime] 批量行情映射失败 %s: %s", canonical, exc)
            continue
        quotes[canonical] = quote

    if quotes:
        with _realtime_cache_lock:
            for canonical, quote in quotes.items():
                _realtime_cache[f"realtime:{canonical}"] = (now, quote)
            if len(_realtime_cache) > _MAX_CACHE_SIZE:
                for key in list(_realtime_cache.keys())[: _MAX_CACHE_SIZE // 5]:
                    _realtime_cache.pop(key, None)
        logger.info("[Realtime] 批量预取命中 %d/%d 只", len(quotes), len(canonical_codes))
    return quotes


def fetch_realtime_quote(
    code: str,
    *,
    force: bool = False,
    manager: Optional[Any] = None,
    deadline: Optional[float] = None,
) -> RealtimeQuote:
    """获取单只实时行情（带 10s TTL 缓存）。

    Args:
        manager: 可选的 DataFetcherManager（批量场景从复用池借，避免每只票重建一套数据源）。
        deadline: 可选的 ``time.monotonic()`` 绝对截止时刻。已过期时不再发起新的上游请求，
            直接返回旧缓存/空行情占位；单飞等待也会被压到剩余预算内。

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

        # 批次预算已用尽：不再等待单飞、也不再起新的上游请求
        if deadline is not None and time.monotonic() >= deadline:
            return _unavailable_quote(code, cache_key)

        # 单飞：已有请求在取同一只票时，等它把结果写进缓存（最多 25s，
        # 批量场景最多等到批次 deadline）
        wait_timeout: Optional[float] = None if deadline is None else max(
            0.05, deadline - time.monotonic()
        )
        with _realtime_inflight_guard:
            flight = _realtime_inflight.get(cache_key)
            is_leader = flight is None
            if is_leader:
                flight = Event()
                _realtime_inflight[cache_key] = flight
        if not is_leader:
            flight.wait(timeout=25 if wait_timeout is None else wait_timeout)
            with _realtime_cache_lock:
                delivered = _realtime_cache.get(cache_key)
            if delivered is not None:
                return delivered[1]
            # 等待超时且对方没落缓存：降级为自己去取一次

    quote: Optional[RealtimeQuote] = None
    mgr = manager
    borrowed = manager is None
    try:
        if mgr is None:
            from data_provider.base import DataFetcherManager

            mgr = DataFetcherManager()
        # 全局闸门：限制同时打上游的行情请求数，避免首屏并发把数据源打到限流
        with _realtime_upstream_gate:
            unified_quote = mgr.get_realtime_quote(code)
        if unified_quote is not None:
            quote = _build_quote(code, unified_quote)
    except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.warning("[Realtime] DataFetcherManager 获取行情失败 %s: %s", code, exc)
    finally:
        # 自己构造的 manager 需要显式释放（如 TickFlow 长连接），
        # 不再依赖 __del__ / GC 时机，避免长连接 CLOSE_WAIT 累积；
        # 批量场景借来的 manager 由调用方归还复用池，不能在这里 close。
        if borrowed and mgr is not None:
            try:
                mgr.close()
            except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.debug("字段提取失败（跳过）")
                pass

    if quote is None:
        # 上游超时/失败时优先回退到上一次的缓存（哪怕已过期），
        # 比直接返回空行情对首屏体验更友好；旧缓存不刷新时间戳，
        # 让下一次请求仍然去尝试上游。
        _finish_realtime_flight(cache_key)
        stale = _realtime_cache.get(cache_key)
        if stale is not None:
            return stale[1]
        quote = _unavailable_quote(code)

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
    deadline_s: Optional[float] = None,
) -> Dict[str, RealtimeQuote]:
    """批量获取实时行情，返回 {代码: RealtimeQuote}。

    供 WebSocket 行情推送循环（market_ticker）与批量接口复用；单只失败不影响其他。

    与之前版本的区别（2026-11-04 线上批量超时排查）：
    - 整批共用一个 **deadline**（默认 REALTIME_BATCH_DEADLINE_S=15s），到点返回已拿到的
      部分结果，其余用旧缓存/占位补齐，绝不让请求无限期挂在后端；
    - manager 从复用池借，不再每只票构造一整套数据源；
    - 同时在跑的任务数有上限（REALTIME_BATCH_MAX_INFLIGHT），避免一次批量请求
      打出上百个线程互相争抢。
    """
    if not codes:
        return {}

    # 去重（保序）：同一只票重复提交只会白白多打一次上游
    unique_codes = list(dict.fromkeys(codes))

    deadline = time.monotonic() + (
        _REALTIME_BATCH_DEADLINE_S if deadline_s is None else float(deadline_s)
    )

    # A 股批量预取：把「每只票一次外呼」压成「每 N 只一次外呼」。
    # 未覆盖/失败的代码不在返回值里，下面仍走原有逐只链路与降级占位。
    prefetched = _prefetch_realtime_quotes_batch(unique_codes, deadline=deadline, force=force)

    def fetch_one(raw_code: str) -> Optional[RealtimeQuote]:
        """借 manager 取一只票；借不到（池满且预算用尽）时返回 None 交给降级逻辑。"""
        try:
            from data_provider.base import canonical_stock_code

            canonical = canonical_stock_code(raw_code)
        except Exception:  # noqa: BLE001 - 规范化失败时按原样兜底
            canonical = raw_code
        # 批量预取刚取回来的价就是本轮最新价，force 场景也直接复用
        hit = prefetched.get(canonical)
        if hit is not None:
            return hit
        mgr = _acquire_realtime_manager(deadline)
        if mgr is None:
            return None
        try:
            return fetch_realtime_quote(raw_code, force=force, manager=mgr, deadline=deadline)
        except Exception as exc:  # noqa: BLE001 - 批量场景单只失败需隔离
            logger.warning("[Realtime] batch fetch error for %s: %s", raw_code, exc)
            return None
        finally:
            _release_realtime_manager(mgr)

    results: Dict[str, RealtimeQuote] = {}
    executor = _get_executor()
    max_inflight = max(1, min(len(unique_codes), _REALTIME_BATCH_MAX_INFLIGHT))
    pending: Dict[Any, str] = {}
    next_index = 0

    while next_index < len(unique_codes) or pending:
        while next_index < len(unique_codes) and len(pending) < max_inflight:
            raw_code = unique_codes[next_index]
            next_index += 1
            pending[executor.submit(fetch_one, raw_code)] = raw_code

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        done, _ = _wait_futures(
            list(pending.keys()), timeout=remaining, return_when=FIRST_COMPLETED
        )
        for future in done:
            raw_code = pending.pop(future)
            try:
                quote = future.result()
            except Exception as exc:  # noqa: BLE001 - 单只失败不阻断整批
                logger.warning("[Realtime] batch future error for %s: %s", raw_code, exc)
                quote = None
            if quote is not None:
                results[raw_code] = quote
        if not done:
            # 等到 deadline 仍无任务完成：剩余代码全部走降级，别再空等
            break

    # 超时 / 未完成 / 单只失败的代码：用旧缓存或占位补齐，保证前端拿到完整数量
    for raw_code in unique_codes:
        if raw_code in results:
            continue
        try:
            from data_provider.base import canonical_stock_code

            canonical = canonical_stock_code(raw_code)
        except Exception:  # noqa: BLE001 - 代码规范化失败时按原样兜底
            canonical = raw_code
        try:
            results[raw_code] = _unavailable_quote(canonical, f"realtime:{canonical}")
        except Exception:  # noqa: BLE001 - 占位构造失败只能放弃这只票
            logger.warning("[Realtime] 占位行情构造失败 %s", raw_code)

    return results


def is_trading_time() -> bool:
    """当前是否为 A 股交易时段（用于行情推送频率调节）。"""
    return _get_market_phase("000001")[1]


# 价格仍在跳动的阶段：盘前集合竞价、连续竞价、收盘集合竞价。
# 午间休市 / 盘后价格不再变化，聚焦个股也回到廉价节奏，避免空烧上游请求。
_ACTIVE_QUOTE_PHASES = {"premarket", "intraday", "closing_auction"}


def is_quote_active_time() -> bool:
    """当前是否处于价格仍在变化的阶段（聚焦个股的高频推送判据）。"""
    return _get_market_phase("000001")[0] in _ACTIVE_QUOTE_PHASES
