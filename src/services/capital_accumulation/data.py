# -*- coding: utf-8 -*-
"""主力吸筹监测的数据装载层：本地日线优先，外部数据源兜底。

边界：
- 只读，不写业务库；
- 本地 ``stock_daily`` 命中即返回（首屏快）；
- 本地缺失时走 ``DataFetcherManager`` 的标准日线链路；
- 可选把当日实时行情并入最后一根日线（只补当日，不改历史），用于盘中感知。
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from src.services.capital_accumulation.engine import _normalize_bars
from src.services.daily_bar_store import is_daily_stale, load_local_daily_rows
from src.services.stock_market_data_service import merge_realtime_bar, realtime_bar_from_quote

logger = logging.getLogger(__name__)

_LOOKBACK_MULTIPLIER = 1.8
_REMOTE_CACHE_TTL = 300.0
_REMOTE_CACHE: dict = {}


def _fetch_remote_bars(stock_code: str, limit: int) -> Tuple[List[Dict[str, Any]], str]:
    from data_provider.base import acquire_data_manager, release_data_manager

    manager = acquire_data_manager()
    try:
        end_date = datetime.now().strftime("%Y-%m-%d")
        start_date = (datetime.now() - timedelta(days=int(limit * _LOOKBACK_MULTIPLIER))).strftime("%Y-%m-%d")
        result = manager.get_daily_data(stock_code, start_date=start_date, end_date=end_date)
        if isinstance(result, tuple):
            frame, source = result
        else:
            frame, source = result, "unknown"
        if frame is None or getattr(frame, "empty", True):
            return [], "error"
        bars: List[Dict[str, Any]] = []
        for record in frame.to_dict("records"):
            bars.append({
                "date": record.get("date") or record.get("日期"),
                "open": record.get("open") or record.get("开盘"),
                "high": record.get("high") or record.get("最高"),
                "low": record.get("low") or record.get("最低"),
                "close": record.get("close") or record.get("收盘"),
                "volume": record.get("volume") or record.get("成交量"),
                "amount": record.get("amount") or record.get("成交额"),
                "pct_chg": record.get("pct_chg") or record.get("涨跌幅"),
            })
        return bars, str(source or "unknown")
    finally:
        release_data_manager(manager)


def _merge_realtime(bars: List[Dict[str, Any]], stock_code: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """把当日实时行情并入最后一根日线；返回 (bars, 行情来源)。"""
    try:
        from src.services.kline_service import fetch_realtime_quote

        quote = fetch_realtime_quote(stock_code)
    except Exception as exc:  # noqa: BLE001 - 实时行情失败时退化为纯日线
        logger.debug("[CapitalAccum] 实时行情不可用 %s: %s", stock_code, exc)
        return bars, None
    bar = realtime_bar_from_quote(quote)
    if bar is None:
        return bars, None
    if bars:
        merge_realtime_bar(bars, bar)
    return bars, quote.data_source


def _remote_bars_cached(stock_code: str, limit: int) -> Tuple[List[Dict[str, Any]], str]:
    """上游近端日线带 5 分钟进程内缓存，避免 30s 轮询把停更标的反复打上游。"""
    entry = _REMOTE_CACHE.get(stock_code)
    now = time.time()
    if entry and now - entry[0] <= _REMOTE_CACHE_TTL:
        return entry[1], entry[2]
    bars, source = _fetch_remote_bars(stock_code, limit)
    if bars:
        if len(_REMOTE_CACHE) >= 128:
            _REMOTE_CACHE.clear()
        _REMOTE_CACHE[stock_code] = (now, bars, source)
    return bars, source


def load_daily_bars(
    stock_code: str,
    *,
    limit: int,
    include_realtime: bool = True,
    min_bars: int = 60,
) -> Tuple[List[Dict[str, Any]], str]:
    """返回按日期升序的日线（最多 ``limit`` 根）与数据来源标识。"""
    bars = load_local_daily_rows(stock_code, max(40, limit))
    source = "local_sqlite"
    if not bars:
        bars, source = _remote_bars_cached(stock_code, limit)
        if not bars:
            return [], source

    bars = _normalize_bars(bars)
    # 本地 stock_daily 由分析任务落库，个股可能停更；停更时改用上游近端序列，
    # 避免 20 日窗口跨断档导致吸筹区间识别失真。
    if source == "local_sqlite" and is_daily_stale(bars[-1]["date"] if bars else None):
        remote_bars, remote_source = _remote_bars_cached(stock_code, limit)
        remote_bars = _normalize_bars(remote_bars)
        if len(remote_bars) >= min_bars and (not bars or remote_bars[-1]["date"] >= bars[-1]["date"]):
            bars, source = remote_bars, remote_source
    if include_realtime:
        bars, realtime_source = _merge_realtime(bars, stock_code)
        if realtime_source:
            source = f"{source}+{realtime_source}"
    if len(bars) > limit:
        bars = bars[-limit:]
    return bars, source
