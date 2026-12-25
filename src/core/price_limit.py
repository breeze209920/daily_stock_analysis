# -*- coding: utf-8 -*-
"""A 股涨跌停价与「上市初期无涨跌幅」窗口的统一口径。

背景（本次修复的两个缺陷）：
1. ``src/core/backtest_engine.py`` 的 T+1 入场用固定 ``>= 昨收 * 1.098`` 判「一字涨停不可买」，
   不区分板块：创业板/科创板（±20%）与北交所（±30%）只要 T+1 开盘涨过 9.8% 就被误判成
   「一字涨停买不进」（实测 10 例中 8 例误判；当日池内 43.2% 的标的涨跌幅上限 > 10%）。
2. ``src/nodes/backtest_engine/backtester.py`` 依赖 ``up_limit`` / ``down_limit`` 两列，但全仓
   没有任何代码产出它们（``factors.py`` 标注为可选），条件恒为 False → 涨跌停检查静默失效，
   等价于「无限涨跌」。

两处统一改为调用本模块：涨跌幅上限复用 ``kronos.service.resolve_price_limit_rate``（已板块感知），
「是否处在无涨跌幅窗口」复用新股系统的板块规则 + 权威上市日（``market_stats_alignment``）。

口径：
- 涨跌幅上限：主板 ±10%（ST ±5%）、创业板/科创板 ±20%、北交所 ±30%；非 A 股不限制。
- 上市初期放宽：创业板/科创板上市后前 5 个交易日**不设**涨跌幅（±∞），北交所首日**不设**涨跌幅，
  主板首日为 ±44%/-36%；四者窗口内一律不做涨跌停过滤（主板首日若按 ±10% 处理，会把大幅高开
  误判成一字涨停，故同样豁免）。这样创业板新股在第 6 个交易日会自动切到真实 ±20%，
  不再与窗口内行为相同。
- 上市日不可得时按「常规涨跌幅」处理（不豁免），与市场统计「宁可少豁免，也不误豁免」一致。
"""

from __future__ import annotations

import logging
import os
from datetime import date, datetime
from pathlib import Path
from typing import Dict, Optional, Tuple

from src.utils.duckdb_read import open_duckdb_readonly

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent.parent

# 上市日 / 上市交易日数缓存（进程内；跨自然日自动重载，避免长驻进程一直用启动时的快照）
_ELAPSED_DAYS: Optional[Dict[str, int]] = None
_LISTING_DATES: Optional[Dict[str, date]] = None
_CACHE_DATE: Optional[date] = None

# 上市早于这么多「自然日」的老股，其无涨跌幅窗口不可能与任何回测区间重叠（回测 lookback 上限约
# 400 个交易日 ≈ 580 自然日），无需做日历换算；同时避免对 2006 年前上市的老股触发
# exchange_calendars 的「日期早于 XSHG 首个交易日」越界告警。
# 注意：这里用上市日期而非「上市交易日数」判断——早于仓库起点的老股取哨兵序号，
# 算出的交易日数（约 379）不足以区分真老股与上市一年内的标的。
_WINDOW_RELEVANT_CALENDAR_DAYS = 600


def _bare(code: str) -> str:
    return str(code or "").strip().split(".")[0]


def _warehouse_path() -> Path:
    raw = os.getenv("MARKET_QUANT_WAREHOUSE_PATH", "")
    path = Path(raw) if raw else ROOT / "data" / "warehouse.duckdb"
    return path if path.is_absolute() else ROOT / path


def _load_from_warehouse() -> Tuple[Dict[str, int], Dict[str, date]]:
    """从日线仓库读取上市交易日数与上市日；辅助表不可用返回两张空表。"""
    try:
        from src.services.market_stats_alignment import (
            load_listing_dates,
            load_listing_elapsed_days,
        )

        path = _warehouse_path()
        if not path.is_file():
            return {}, {}

        con = open_duckdb_readonly(str(path))
        try:
            return load_listing_elapsed_days(con), load_listing_dates(con)
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001 - 辅助表不可用时按「未知」处理
        logger.warning("[PriceLimit] 上市日辅助表加载失败，按「未知」处理: %s", exc)
        return {}, {}


def reset_cache() -> None:
    """清空进程内缓存（测试或仓库刷新后调用）。"""
    global _ELAPSED_DAYS, _LISTING_DATES, _CACHE_DATE
    _ELAPSED_DAYS = None
    _LISTING_DATES = None
    _CACHE_DATE = None


def _ensure_cache() -> None:
    """加载缓存；跨自然日自动重载。

    上市日表由日线仓库刷新流程更新，而服务进程常驻——若只加载一次，`listing_elapsed_days`
    会一直返回启动当天的值，随天数累积低估上市交易日数，导致窗口边缘个股被持续误豁免。
    """
    global _ELAPSED_DAYS, _LISTING_DATES, _CACHE_DATE
    today = date.today()
    if _ELAPSED_DAYS is None or _LISTING_DATES is None or _CACHE_DATE != today:
        _ELAPSED_DAYS, _LISTING_DATES = _load_from_warehouse()
        _CACHE_DATE = today


def _as_date(value) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def listing_elapsed_days(code: str, as_of=None) -> Optional[int]:
    """该股在 ``as_of``（默认最新交易日）是上市以来第几个交易日；上市日未知返回 None。

    ``as_of`` 可以是**未来**日期（T+1 入场日、预测日、回测推演的未来 bar）：此时必须
    从当前生效交易日向前数，否则未来第 N 个交易日会沿用「今天」的交易日数。
    此前 ``target >= effective`` 一律返回 ``today_elapsed``，使创业板第 4~6 个交易日
    都得到同一个交易日数（第 6 天仍落在 5 日无涨跌幅窗口内），表现为
    「上市第 6 个交易日仍按无限涨跌处理」——涨停价/跌停价双双为 None。
    """
    _ensure_cache()
    bare = _bare(code)
    today_elapsed = (_ELAPSED_DAYS or {}).get(bare)
    if today_elapsed is None:
        return None
    target = _as_date(as_of)
    if target is None:
        return int(today_elapsed)
    from src.core.trading_calendar import count_trading_days, get_effective_trading_date

    effective = get_effective_trading_date("cn")
    if target == effective:
        return int(today_elapsed)
    if target > effective:
        span = count_trading_days("cn", effective, target)  # 含首尾
        return int(today_elapsed) + (int(span) - 1)
    span = count_trading_days("cn", target, effective)  # 含首尾
    return int(today_elapsed) - (int(span) - 1)


def no_limit_window_days(code: str) -> Tuple[str, int]:
    """返回 (板块, 无涨跌幅窗口交易日数)：主板 1 / 创业板·科创板 5 / 北交所 1。"""
    from src.services.new_stock_service import board_no_limit_window

    return board_no_limit_window(_bare(code))


def in_no_limit_window(code: str, as_of=None) -> bool:
    """是否处在上市初期无涨跌幅窗口内（窗口内不做涨跌停过滤）。

    上市日不可得时返回 False：宁可把新股按常规涨跌幅限制，也不要把老股/常规股当成无限制。
    """
    elapsed = listing_elapsed_days(code, as_of)
    if elapsed is None:
        return False
    _board, window = no_limit_window_days(code)
    return 0 < int(elapsed) <= int(window)


def regular_trading_start_date(code: str, as_of=None) -> Optional[date]:
    """该股无涨跌幅窗口结束后的第一个交易日（转常规日）；上市日未知返回 None。

    仅当上市日可能落在回测区间内时才做日历换算：锚点日期（默认今天）距上市日超过
    600 个自然日时，窗口不可能仍有效，直接返回 None。历史回测须传入其首个数据日期，
    否则当前日期的快速跳过逻辑会误把「当前已上市很久、但历史区间正好覆盖 IPO」当成无豁免。
    该快速跳过也避免对 2006 年之前上市的老股触发 exchange_calendars 越界告警。
    """
    _ensure_cache()
    listing = (_LISTING_DATES or {}).get(_bare(code))
    if listing is None:
        return None

    reference_date = _as_date(as_of) or date.today()
    if (reference_date - listing).days > _WINDOW_RELEVANT_CALENDAR_DAYS:
        return None

    from src.core.trading_calendar import nth_trading_day

    _board, window = no_limit_window_days(code)
    return nth_trading_day("cn", listing, int(window) + 1)


def board_limit_rate(code: str, name: Optional[str] = None) -> Optional[float]:
    """板块涨跌幅上限（小数）；非 A 股返回 None（无限制）。"""
    from src.services.kronos.service import resolve_price_limit_rate

    return resolve_price_limit_rate(code, name)


def price_limit_for_new_listing(code: str, age: Optional[int]) -> Optional[float]:
    """新股上市初期的**有效**涨跌幅上限：无涨跌幅窗口内返回 None（不裁剪）。

    为什么单独给一个入口：``resolve_price_limit_rate`` 只按板块给 ±10%/±20%/±30%，
    不知道标的处在上市初期无涨跌幅窗口（创业板/科创板前 5 个交易日、北交所/主板首日）。
    新股预测只有 1~19 根日线，``age`` 就是它上市以来的交易日数，无需依赖上市日辅助表：
    - ``age`` 落在窗口内 → None（调用方据此跳过涨跌停裁剪）
    - 窗口外 / 未知 → 回退板块常规上限
    """
    if age is None:
        return board_limit_rate(code)
    try:
        _board, window = no_limit_window_days(code)
        if 0 < int(age) <= int(window):
            return None
    except Exception:  # noqa: BLE001 - 板块未知时按常规涨跌幅处理
        pass
    return board_limit_rate(code)


def limit_prices(
    code: str,
    prev_close: Optional[float],
    as_of=None,
    name: Optional[str] = None,
) -> Tuple[Optional[float], Optional[float]]:
    """按板块给出 (涨停价, 跌停价)；无涨跌幅限制（非 A 股或在窗口内）返回 (None, None)。"""
    if prev_close is None or prev_close <= 0:
        return None, None
    if in_no_limit_window(code, as_of):
        return None, None
    rate = board_limit_rate(code, name)
    if rate is None:
        return None, None
    return round(prev_close * (1 + rate), 4), round(prev_close * (1 - rate), 4)


def effective_prediction_limit_rate(
    limit_rate: Optional[float],
    ewma_vol: Optional[float] = None,
) -> Optional[float]:
    """Return the per-day prediction cap, optionally tightened by historical volatility."""
    if limit_rate is None or limit_rate <= 0:
        return None
    effective = float(limit_rate)
    try:
        vol = float(ewma_vol) if ewma_vol is not None else 0.0
    except (TypeError, ValueError):
        vol = 0.0
    if vol > 0:
        effective = min(effective, max(vol * 3.0, 0.03))
    return max(0.001, effective)


def clip_interval_to_price_limits(
    lower: float,
    upper: float,
    *,
    prev_close: float,
    days_ahead: int = 1,
    limit_rate: Optional[float] = None,
    ewma_vol: Optional[float] = None,
) -> Tuple[float, float]:
    """Clip a forecast interval to the cumulative A-share price-limit envelope.

    A single day is bounded by ``prev_close * (1 +/- limit_rate)``. Multi-day
    close intervals compound the daily limit from the same anchor, which is the
    tightest valid envelope for a close price on the target day.
    """
    if prev_close <= 0:
        return float(lower), float(upper)
    effective = effective_prediction_limit_rate(limit_rate, ewma_vol)
    if effective is None:
        return float(lower), float(upper)

    horizon = max(1, int(days_ahead or 1))
    upper_cap = float(prev_close) * ((1.0 + effective) ** horizon)
    lower_cap = max(0.01, float(prev_close) * ((1.0 - effective) ** horizon))
    raw_lower = float(lower)
    raw_upper = float(upper)
    if raw_lower > raw_upper:
        raw_lower, raw_upper = raw_upper, raw_lower
    clipped_lower = max(raw_lower, lower_cap)
    clipped_upper = min(raw_upper, upper_cap)
    if clipped_lower > clipped_upper:
        # If the forecast interval is wholly outside the legal envelope, collapse
        # to the nearest valid edge; swapping endpoints would leak an illegal price.
        edge = lower_cap if raw_upper < lower_cap else upper_cap
        return edge, edge
    return clipped_lower, clipped_upper


#: 主板 ST（±5%）的涨幅兜底区间：仓库/台账常拿不到股票名称，用涨幅近似 ST 涨停。
_ST_PCT_LOW = 4.7
_ST_PCT_HIGH = 9.7


def is_limit_up_close(
    *,
    code: str,
    high: Optional[float],
    close: Optional[float],
    pct_chg: Optional[float],
    name: str = "",
) -> bool:
    """单条记录：**收盘是否封在涨停价**（板块自适应；给名字时按 ST ±5%）。

    与 ``limit_up_sealed_mask`` 同一口径，供「连板晋级率标定」与「打板概率台账」共用，
    避免各处各写一套涨停判定。
    """
    try:
        h = float(high)
        c = float(close)
        p = float(pct_chg)
    except (TypeError, ValueError):
        return False
    if h <= 0 or c <= 0 or c < h * 0.999:
        return False
    rate = board_limit_rate(code, name)
    if rate is None:
        return False
    if p >= rate * 100 - 0.3:
        return True
    # 主板 ST（±5%）：无 ST 标记时用「涨幅 4.7%~9.7% 且收在最高」兜底。
    return rate == 0.10 and _ST_PCT_LOW <= p < _ST_PCT_HIGH


def limit_up_sealed_mask(codes, highs, closes, pct_chgs):
    """向量化的 :func:`is_limit_up_close`（按板块前缀取涨跌幅上限），返回布尔数组。

    标定脚本要遍历百万级日线，逐行调用 :func:`board_limit_rate` 太慢，故在此提供同一口径的
    向量实现；两处规则必须保持一致（同文件、同常量）。
    """
    import numpy as np

    code_arr = np.asarray([str(c) for c in codes])
    high = np.asarray(highs, dtype=float)
    close = np.asarray(closes, dtype=float)
    pct = np.asarray(pct_chgs, dtype=float)
    rate = np.full(len(code_arr), 0.10, dtype=float)
    growth = (
        np.char.startswith(code_arr, "300")
        | np.char.startswith(code_arr, "301")
        | np.char.startswith(code_arr, "688")
        | np.char.startswith(code_arr, "689")
    )
    rate[growth] = 0.20
    bse = (
        np.char.startswith(code_arr, "4")
        | np.char.startswith(code_arr, "8")
        | np.char.startswith(code_arr, "92")
    )
    rate[bse] = 0.30
    at_high = (close > 0) & (high > 0) & (close >= high * 0.999)
    main_st = (rate == 0.10) & (pct >= _ST_PCT_LOW) & (pct < _ST_PCT_HIGH)
    return at_high & ((pct >= rate * 100 - 0.3) | main_st)
