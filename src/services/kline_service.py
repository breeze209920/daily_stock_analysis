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
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import RLock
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
_MAX_WORKERS = 100
_MAX_CACHE_SIZE = 1000  # 最大缓存条目数

_realtime_cache: Dict[str, Tuple[float, RealtimeQuote]] = {}
_realtime_cache_lock = RLock()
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
    return "postmarket", False


def _build_quote(code: str, unified_quote: Any) -> RealtimeQuote:
    """将 UnifiedRealtimeQuote 映射为 API RealtimeQuote（与端点逻辑一致）。"""
    # Pool-first (read-only, never DDL): if any user has quoted this stock recently,
    # serve it from the shared pool in microseconds and skip the multi-source fallback
    # (that fallback is what made clicking a stock slow).
    try:
        from src.services import stock_pool as _pool_read

        _pooled = _pool_read.get_stock_readonly(code)
        if _pooled:
            _payload = _pooled.get("payload") or {}
            _stamp = _pooled.get("data_ts") or _pooled.get("updated_at")
            if _stamp and _payload.get("price") is not None:
                from datetime import datetime as _dt, timezone as _tz

                _parsed = _dt.fromisoformat(str(_stamp))
                if _parsed.tzinfo is None:
                    _parsed = _parsed.replace(tzinfo=_tz.utc)
                if (_dt.now(_tz.utc) - _parsed).total_seconds() <= 60:
                    from api.v1.schemas.kline import RealtimeQuote as _RQ

                    return _RQ(
                        stock_code=_pooled.get("code") or code,
                        stock_name=_pooled.get("name") or _payload.get("stock_name"),
                        price=_payload.get("price"),
                        open=_payload.get("open"),
                        high=_payload.get("high"),
                        low=_payload.get("low"),
                        prev_close=_payload.get("prev_close"),
                        change=_payload.get("change"),
                        change_pct=_payload.get("change_pct"),
                        volume=_payload.get("volume"),
                        amount=_payload.get("amount"),
                    )
    except Exception as exc:  # noqa: BLE001 - fall through to the normal upstream path
        logger.debug("pool-first read skipped for %s: %s", code, exc)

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


def fetch_realtime_quote(code: str) -> RealtimeQuote:
    """获取单只实时行情（带 10s TTL 缓存）。

    数据源全部失败时返回空行情占位（data_source="unavailable"），不抛异常。
    """
    from data_provider.base import canonical_stock_code

    code = canonical_stock_code(code)

    cache_key = f"realtime:{code}"
    with _realtime_cache_lock:
        cached = _realtime_cache.get(cache_key)
        if cached is not None and time.monotonic() - cached[0] < _REALTIME_CACHE_TTL:
            return cached[1]

    updated_at = datetime.now().isoformat()
    market_phase, is_trading = _get_market_phase(code)

    quote: Optional[RealtimeQuote] = None
    mgr = None
    try:
        from data_provider.base import DataFetcherManager

        mgr = DataFetcherManager()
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
    # ???????????????????????????UI ??????????
    # ????????????????????????????? fallback?
    try:
        import threading as _threading

        from src.services import stock_pool as _pool_write

        _snapshot = quote.model_dump() if hasattr(quote, "model_dump") else None
        if _snapshot and _snapshot.get("price") is not None:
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


def get_multi_realtime_quotes(codes: List[str]) -> Dict[str, RealtimeQuote]:
    """批量获取实时行情，返回 {代码: RealtimeQuote}（并发 max_workers=10）。

    供 WebSocket 行情推送循环（market_ticker）与批量接口复用；单只失败不影响其他。
    """
    if not codes:
        return {}

    def fetch_one(code: str):
        try:
            return code, fetch_realtime_quote(code)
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
