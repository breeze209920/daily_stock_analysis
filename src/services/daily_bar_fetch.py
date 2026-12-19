# -*- coding: utf-8 -*-
"""日线行情取数公共服务（唯一实现）。

背景（架构重构 2026-12-19）：
    该函数原定义在 ``api/v1/endpoints/kline.py`` 的 ``_fetch_daily_bars``，
    但被多个业务层模块（monitor_agents / screening_service / websocket / dashboard）
    跨层反向引用——接口层的私有函数事实成了公共服务，构成分层倒置。
    本模块把它作为 **唯一实现** 下沉到 services 层；kline.py 保留同名别名转发，
    业务层直接依赖本模块，切断 ``src/ -> api/`` 的反向引用。

职责：
    通过 DataFetcherManager 获取个股日线；A 股宽基/板块指数走 akshare 指数通道。
    返回 ``(DataFrame | None, source_name)``。

依赖方向：
    仅依赖 ``data_provider.base``（数据源适配层），不 import api/ 或 src/services 其它模块，
    因此不会引入循环依赖。取数逻辑与 fallback 链与原实现逐字一致，行为零偏差。
"""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timedelta
from typing import Dict, Optional, Tuple

import pandas as pd

logger = logging.getLogger(__name__)

_LOOKBACK_MULTIPLIER = 1.6

# A 股主要指数 → akshare 指数日线 symbol。
# 只收录本系统首页盯盘需要的宽基与板块指数，避免把任意带前缀代码当指数。
_CN_INDEX_SYMBOLS: Dict[str, str] = {
    "SH000001": "sh000001",  # 上证指数
    "SH000016": "sh000016",  # 上证50
    "SH000300": "sh000300",  # 沪深300
    "SH000688": "sh000688",  # 科创50
    "SH000905": "sh000905",  # 中证500
    "SZ399001": "sz399001",  # 深证成指
    "SZ399005": "sz399005",  # 中小100
    "SZ399006": "sz399006",  # 创业板指
}

_CN_INDEX_NAMES: Dict[str, str] = {
    "SH000001": "上证指数",
    "SH000016": "上证50",
    "SH000300": "沪深300",
    "SH000688": "科创50",
    "SH000905": "中证500",
    "SZ399001": "深证成指",
    "SZ399005": "中小100",
    "SZ399006": "创业板指",
}


def cn_index_symbol(stock_code: str) -> Optional[str]:
    """指数代码 → akshare 指数 symbol；非指数返回 None。"""
    key = _cn_index_key(stock_code)
    return _CN_INDEX_SYMBOLS.get(key) if key else None


def cn_index_name(stock_code: str) -> Optional[str]:
    """指数代码 → 指数中文名；非指数返回 None。"""
    key = _cn_index_key(stock_code)
    return _CN_INDEX_NAMES.get(key) if key else None


def _cn_index_key(stock_code: str) -> Optional[str]:
    """把带交易所标识的指数代码归一成 `SH000001` 形式；非指数返回 None。"""
    raw = (stock_code or "").strip().upper()
    prefixed = re.match(r"^(SH|SS|SZ)(\d{6})$", raw)
    suffixed = re.match(r"^(\d{6})\.(SH|SS|SZ)$", raw)
    if prefixed:
        market, digits = prefixed.groups()
    elif suffixed:
        digits, market = suffixed.groups()
    else:
        return None
    code = ("SH" if market in ("SH", "SS") else "SZ") + digits
    return code if code in _CN_INDEX_SYMBOLS else None


def _fetch_index_daily_bars(symbol: str, days: int) -> Tuple[Optional[pd.DataFrame], str]:
    """通过 akshare 指数日线通道获取 A 股指数行情（新浪源，指数不复权）。"""
    try:
        from data_provider.akshare_fetcher import fetch_index_daily_sina

        frame = fetch_index_daily_sina(symbol)
    except Exception as exc:  # noqa: BLE001 - 指数源失败交由上层降级
        logger.warning("[KLine] 获取指数日线失败 %s: %s", symbol, exc)
        return None, "error"
    if frame is None or frame.empty or "close" not in frame.columns:
        return None, "error"

    frame = frame.copy()
    frame["date"] = pd.to_datetime(frame["date"])
    cutoff = datetime.now() - timedelta(days=int(days * _LOOKBACK_MULTIPLIER))
    frame = frame[frame["date"] >= cutoff]
    for col in ("open", "high", "low", "close", "volume"):
        if col in frame.columns:
            frame[col] = pd.to_numeric(frame[col], errors="coerce")
    if "amount" not in frame.columns:
        frame["amount"] = 0.0
    frame = frame.dropna(subset=["open", "high", "low", "close"]).sort_values("date")
    if frame.empty:
        return None, "error"
    frame = frame.reset_index(drop=True)
    frame["pct_chg"] = (frame["close"].pct_change() * 100).round(2)
    return frame, "akshare_index"


def fetch_daily_bars(stock_code: str, days: int) -> Tuple[Optional[pd.DataFrame], str]:
    """通过 DataFetcherManager 获取日线数据，返回 (DataFrame, source_name)。

    带 3 次重试应对偶发网络抖动；重试共用同一 DataFetcherManager 实例。
    """
    index_symbol = cn_index_symbol(stock_code)
    if index_symbol:
        return _fetch_index_daily_bars(index_symbol, days)

    for attempt in range(3):
        try:
            from data_provider.base import acquire_data_manager, release_data_manager

            manager = acquire_data_manager()
            try:
                end_date = datetime.now().strftime("%Y-%m-%d")
                start_dt = datetime.now() - timedelta(days=int(days * _LOOKBACK_MULTIPLIER))
                start_date = start_dt.strftime("%Y-%m-%d")
                result = manager.get_daily_data(stock_code, start_date=start_date, end_date=end_date)
            finally:
                release_data_manager(manager)
            if isinstance(result, tuple):
                df, src = result
                source = src if src else getattr(manager, "_last_successful_fetcher", "unknown") or "unknown"
            else:
                df = result
                source = getattr(manager, "_last_successful_fetcher", "unknown") or "unknown"
            return df, source
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
            if attempt < 2:
                time.sleep(0.5)
                continue
            logger.warning("[KLine] 获取日线失败 %s (重试 %d 次): %s", stock_code, attempt, exc)
            return None, "error"
    return None, "error"


def get_stock_name(stock_code: str) -> Optional[str]:
    """股票代码 → 名称（通过 DataFetcherManager 复用池，与取数同款）。

    架构重构 2026-12-19：原 ``api/v1/endpoints/kline.py::_get_stock_name``
    被 screening_service 跨层引用，下沉为 services 唯一实现；kline.py 保留别名转发。
    """
    try:
        from data_provider.base import acquire_data_manager, release_data_manager

        mgr = acquire_data_manager()
        try:
            return mgr.get_stock_name(stock_code)
        finally:
            release_data_manager(mgr)
    except Exception as exc:  # noqa: BLE001 - 审计 H3：补降级留痕
        logger.debug("[KLine] 获取股票名称失败 %s: %s", stock_code, exc)
        return None
