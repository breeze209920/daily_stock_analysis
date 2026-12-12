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


def pct_change(current: Optional[float], base: Optional[float]) -> Optional[float]:
    """``current`` 相对 ``base`` 的百分比变动；任一缺失或 ``base`` 为 0 时返回 ``None``。"""
    if current is None or not base:
        return None
    return (current / base - 1.0) * 100.0
