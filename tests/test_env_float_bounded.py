# -*- coding: utf-8 -*-
"""src/utils/env.py env_float_bounded 的等价性与边界测试。

该函数收敛自 kronos / quant 四个模块内字节级相同的私有 _env_float 副本，
本文件锁定其行为契约，防止后续改动引入语义漂移。
"""
import math

import pytest

from src.utils.env import env_float_bounded


def _legacy_impl(name, default, *, minimum, maximum):
    """收敛前 4 份私有 _env_float 的原实现（逐字节一致）。"""
    import os
    try:
        value = float(os.getenv(name, str(default)) or default)
    except (TypeError, ValueError):
        return default
    if value != value:  # NaN
        return default
    return max(minimum, min(maximum, value))


@pytest.mark.parametrize(
    "raw,default,minimum,maximum",
    [
        ("0.5", 0.3, 0.0, 1.0),
        ("abc", 0.3, 0.0, 1.0),      # 非法值 -> default
        ("nan", 0.3, 0.0, 1.0),      # NaN -> default（关键：不是 maximum）
        ("NaN", 0.7, 0.0, 1.0),
        ("5", 0.3, 0.0, 1.0),        # 超上界 -> maximum
        ("-5", 0.3, 0.0, 1.0),       # 超下界 -> minimum
        ("", 0.3, 0.0, 1.0),         # 空串 -> default
        ("0.001", 0.3, 0.5, 0.999),  # 低于 minimum -> minimum
        ("inf", 0.3, 0.0, 1.0),      # inf 夹紧 -> maximum
    ],
)
def test_equivalent_to_legacy_impl(monkeypatch, raw, default, minimum, maximum):
    name = "DSA_TEST_ENV_FLOAT"
    monkeypatch.setenv(name, raw)
    assert env_float_bounded(name, default, minimum=minimum, maximum=maximum) == _legacy_impl(
        name, default, minimum=minimum, maximum=maximum
    )


def test_nan_falls_back_to_default_not_maximum(monkeypatch):
    """NaN 必须回落 default，而非被 min/max 夹到边界（与普通 env_float 的关键差异）。"""
    monkeypatch.setenv("DSA_TEST_NAN", "nan")
    result = env_float_bounded("DSA_TEST_NAN", 0.42, minimum=0.0, maximum=1.0)
    assert result == 0.42
    assert not math.isnan(result)


def test_missing_env_returns_default(monkeypatch):
    monkeypatch.delenv("DSA_TEST_MISSING", raising=False)
    assert env_float_bounded("DSA_TEST_MISSING", 0.25, minimum=0.0, maximum=1.0) == 0.25
