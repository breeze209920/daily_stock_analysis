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


def env_int(
    name: str,
    default: int,
    minimum: int = 0,
    maximum: int = 2**31 - 1,
) -> int:
    raw = (os.getenv(name, "") or "").strip()
    if not raw:
        return default
    try:
        value = int(float(raw))
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))
