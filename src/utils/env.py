# -*- coding: utf-8 -*-
"""环境变量解析工具：非法值一律回落到默认值，避免单个手误配置打挂调用方。"""

from __future__ import annotations

import os


def env_bool(name: str, default: bool) -> bool:
    raw = (os.getenv(name, "") or "").strip().lower()
    if not raw:
        return default
    return raw not in {"0", "false", "off", "no"}


def env_float(
    name: str,
    default: float,
    minimum: float = 0.0,
    maximum: float = 1e9,
) -> float:
    raw = (os.getenv(name, "") or "").strip()
    if not raw:
        return default
    try:
        return max(minimum, min(maximum, float(raw)))
    except (TypeError, ValueError):
        return default


def env_float_bounded(
    name: str,
    default: float,
    *,
    minimum: float,
    maximum: float,
) -> float:
    """解析环境变量为浮点数并夹到 [minimum, maximum]，非法值与 NaN 回落默认值。

    与 :func:`env_float` 的差别：min/max 为必填关键字参数，且显式拦截 NaN
    （``float("nan")`` 不落入 ``env_float`` 的 ValueError 分支，会污染下游计算）。
    语义对齐历史上 kronos / quant 各模块内的私有 ``_env_float`` 副本。
    """
    try:
        value = float(os.getenv(name, str(default)) or default)
    except (TypeError, ValueError):
        return default
    if value != value:  # NaN
        return default
    return max(minimum, min(maximum, value))


def env_int(
    name: str,
    default: int,
    minimum: int = 0,
    maximum: int = 2**31 - 1,
    *,
    strict: bool = False,
) -> int:
    """解析环境变量为整数并夹到 ``[minimum, maximum]``，非法值回落 ``default``。

    默认走 ``int(float(raw))``，可容忍 ``"3.0"`` 这类带小数的配置写法；
    ``strict=True`` 改用 ``int(raw)``，逐字对齐历史各模块私有 ``_env_int`` 副本
    （``"2.7"`` / ``"1e3"`` 一律视为非法回落），供其归拢后零行为偏差替换。
    """
    raw = (os.getenv(name, "") or "").strip()
    if not raw:
        return default
    try:
        value = int(raw) if strict else int(float(raw))
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))
