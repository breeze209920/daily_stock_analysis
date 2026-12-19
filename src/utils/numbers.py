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


def finite_float(value: Any) -> Optional[float]:
    """严格浮点清洗：``None`` / ``bool`` / 非法值 / NaN / Inf 一律返回 ``None``。

    与 :func:`optional_float` 的唯一差别是显式排除 ``bool``（``float(True)`` 会是
    ``1.0``，但业务上布尔值不应被当作数值）。语义逐字对齐历史各服务模块中
    名叫 ``_num`` 的私有副本，供其归拢后作为统一实现使用，保证零行为偏差。
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def finite_float_or(value: Any, default: float = 0.0) -> float:
    """严格浮点清洗，失败回落 ``float(default)``（对齐 global_strategy 一组 ``_num``）。

    语义逐字对齐历史 ``global_strategy`` / ``entry_timing`` / ``exit_policy``
    私有 ``_num``：``float(value)`` → 非法/NaN/Inf 回落 ``float(default)``，
    bool 按 ``float`` 语义处理（不排除）。
    """
    number = optional_float(value)
    return float(default) if number is None else number


def loose_float_or(value: Any, default: float = 0.0) -> float:
    """宽松浮点清洗，失败原样回落 ``default``（对齐 ohlc_quality 一组 ``_num``）。

    语义逐字对齐历史 ``ohlc_quality`` / ``universe`` 私有 ``_num``：
    ``float(value)`` → 非法/NaN 回落 ``default``（**不转 float**），Inf 原样保留，
    bool 按 ``float`` 语义处理（不排除）。
    """
    number = loose_float(value)
    return default if number is None else number


def pct_change(current: Optional[float], base: Optional[float]) -> Optional[float]:
    """``current`` 相对 ``base`` 的百分比变动；任一缺失或 ``base`` 为 0 时返回 ``None``。"""
    if current is None or not base:
        return None
    return (current / base - 1.0) * 100.0
