# -*- coding: utf-8 -*-
"""src/utils/numbers.py loose_float 的等价性与边界测试。

该函数收敛自 crawler/market_force_map/prediction_deviation_guard/next_day_fusion
四个模块内字节级相同的私有 _num 副本，本文件锁定其行为契约，
尤其锁定「只挡 NaN、保留 Inf」这一与 optional_float 的关键差异。
"""
import math

import pytest

from src.utils.numbers import loose_float, optional_float


def _legacy_impl(value):
    """收敛前 4 份私有 _num 的原实现（逐字节等价）。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


@pytest.mark.parametrize(
    "value",
    ["1.5", "0", "-3.25", "abc", "", "nan", "NaN", "inf", "-inf", "1e309", None, True, False],
)
def test_equivalent_to_legacy_impl(value):
    expected = _legacy_impl(value)
    actual = loose_float(value)
    if isinstance(expected, float) and math.isnan(expected):
        assert math.isnan(actual)
    else:
        assert actual == expected


def test_preserves_inf_unlike_optional_float():
    """Inf 必须原样保留（与 optional_float 的关键差异）。"""
    assert loose_float("inf") == math.inf
    assert loose_float("-inf") == -math.inf
    assert optional_float("inf") is None  # 对照：严格版挡掉


def test_nan_returns_none():
    assert loose_float("nan") is None
