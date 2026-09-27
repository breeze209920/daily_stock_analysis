# -*- coding: utf-8 -*-
"""模拟交易平台的 A 股「当日可否成交」规则：涨跌停与停牌。

涨跌停的板块规则统一走 ``src/core/price_limit.py``，不在此重复实现：

- 涨跌幅上限：主板 ±10%（ST ±5%）、创业板/科创板 ±20%、北交所 ±30%（43/81/82/83/87/88/92）；
- 上市初期无涨跌幅窗口内不拦截（创业板/科创板前 5 个交易日、北交所首日、主板首日）；
- 非 A 股（港/美）不拦截；前收取不到时不拦截（宁可少拦，不误拦）。

拦截原因编码：

- ``limit_up_sealed`` / ``limit_down_sealed``：一字板——当日最低价已触及涨停价（封板买不进）/
  当日最高价已触及跌停价（封死卖不出）；
- ``beyond_limit_up`` / ``beyond_limit_down``：成交价越过当日板块涨跌停价；
- ``suspended``：当日无成交量（``volume <= 0``，停牌）——买不进也卖不出。
  注意：只识别「有 bar 但零成交」，整根 bar 缺失时无法在 bar 级别判定为停牌。

平台把沪深京三市统一归入 ``market="cn"``（见 ``instruments.normalize_market``），
北交所的差别只体现在 ``src/core/price_limit.py`` 给出的 ±30% 上限上。

T+1 不在本模块：它依赖成交记录（当日买入数量），在 ``OrderService`` 下单时强制。
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Optional

_EPS = 1e-6
_LIMITED_MARKETS = frozenset({"cn"})


def bar_date_from_epoch(timestamp_utc: Any) -> Optional[date]:
    """把 ``EquityBar.timestamp_utc``（epoch 秒）转成日期，供上市初期窗口判定。"""
    try:
        return datetime.fromtimestamp(int(timestamp_utc), tz=timezone.utc).date()
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def resolve_limits(
    *,
    market: str,
    symbol: str,
    prev_close: Any,
    as_of: Any = None,
    name: Optional[str] = None,
) -> tuple[Optional[float], Optional[float]]:
    """按板块返回 (涨停价, 跌停价)；不拦截时返回 (None, None)。

    ``prev_close`` 可以是任意可转 float 的值（原始缺失时传 None 即可）。
    """
    if str(market or "").strip().lower() not in _LIMITED_MARKETS:
        return None, None
    try:
        previous = float(prev_close)
    except (TypeError, ValueError):
        return None, None
    if previous <= 0:
        return None, None
    try:
        from src.core.price_limit import limit_prices

        return limit_prices(str(symbol or ""), previous, as_of=as_of, name=name)
    except Exception:  # noqa: BLE001 - 上市日/日历不可用时按「不拦截」处理，与既往行为一致
        return None, None


def _as_float(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def block_reason(
    *,
    side: str,
    reference_price: Any,
    up_limit: Optional[float],
    down_limit: Optional[float],
    high: Any = None,
    low: Any = None,
    volume: Any = None,
) -> Optional[str]:
    """返回拦截原因编码；``None`` 表示放行。

    ``high`` / ``low`` 为当日最高/最低价（一字板判定），``volume`` 为当日成交量（停牌判定）；
    不传则该条规则不参与判定。
    """
    clean_side = str(side or "").strip().lower()
    if clean_side not in {"buy", "sell"}:
        return None

    # 停牌优先：当日无成交量时该 bar 的价格没有意义，不参与涨跌停判定
    volume_value = _as_float(volume)
    if volume_value is not None and volume_value <= 0:
        return "suspended"

    limit_price = up_limit if clean_side == "buy" else down_limit
    if limit_price is None:
        return None
    limit_price = float(limit_price)

    extreme_value = _as_float(low if clean_side == "buy" else high)
    if extreme_value is not None:
        if clean_side == "buy" and extreme_value >= limit_price - _EPS:
            return "limit_up_sealed"
        if clean_side == "sell" and extreme_value <= limit_price + _EPS:
            return "limit_down_sealed"

    price = _as_float(reference_price)
    if price is None or price <= 0:
        return None
    if clean_side == "buy" and price > limit_price + _EPS:
        return "beyond_limit_up"
    if clean_side == "sell" and price < limit_price - _EPS:
        return "beyond_limit_down"
    return None
