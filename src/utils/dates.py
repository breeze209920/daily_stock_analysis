# -*- coding: utf-8 -*-
"""服务层共用的日期工具。

``market_stats_alignment`` 与 ``new_stock_service`` 此前各自实现了一份 ``_as_date``
（把名录 / DuckDB / baostock 返回的日期值统一转成 ``date``），函数体逐字相同，仅
docstring 措辞不同。这里提供单一份实现，调用方用 ``as_date as _as_date`` 委托，
保持原调用点零改动。

注意：``prediction_verification_service`` / ``core.price_limit`` 中的同名 ``_as_date``
语义不同（前者用 ``fromisoformat`` 处理带时区的 ISO 串并留降级日志，后者判定口径亦异），
**不在本工具合并范围**，避免把不同语义混为一处。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Optional


def as_date(value: Any) -> Optional[date]:
    """把日期值统一转换为 ``date``（兼容 ``None`` / datetime / date / ``YYYY-MM-DD`` 前缀字符串）。

    非法值返回 ``None``，不抛异常。逐字沿用两处原实现：
    ``datetime.strptime(str(value)[:10], "%Y-%m-%d").date()``。
    """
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
