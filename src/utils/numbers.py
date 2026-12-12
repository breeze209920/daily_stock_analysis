# -*- coding: utf-8 -*-
"""服务层共用的可空数值工具。

主力吸筹与盘中监测等模块此前各自实现了一份 ``_num``（浮点清洗）与 ``_pct``
（相对变动百分比），口径略有差异；这里提供单一份实现，避免继续复制。
"""

from __future__ import annotations

import math
from typing import Any, Optional


def optional_float(value: Any) -> Optional[float]:
    """尽力转 ``float``；``None`` / 非法值 / NaN / Inf 统一返回 ``None``。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def loose_float(value: Any) -> Optional[float]:
    """尽力转 ``float``；仅 ``None`` / 非法值 / NaN 返回 ``None``，Inf 原样保留。

    与 :func:`optional_float` 的差别仅在 Inf 处理：本函数保留 ``float('inf')``，
    语义对齐历史各服务模块内的私有 ``_num`` 副本。用于下游会自行 clamp / 比较
    的宽松数值清洗场景（如行情价格、涨跌幅字段），不改变其原有的 Inf 行为。
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None  # NaN guard, 保留 Inf


def pct_change(current: Optional[float], base: Optional[float]) -> Optional[float]:
    """``current`` 相对 ``base`` 的百分比变动；任一缺失或 ``base`` 为 0 时返回 ``None``。"""
    if current is None or not base:
        return None
    return (current / base - 1.0) * 100.0
