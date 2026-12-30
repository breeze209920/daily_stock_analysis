# -*- coding: utf-8 -*-
"""数值解析助手 ``safe_float`` / ``env_float`` / ``env_int`` 的属性测试（Hypothesis）。

对应历史修复「共享数值解析助手对 NaN/Inf 输入的回退加固」：
- 任何输入都不得抛出异常，且结果必须是有限浮点数（默认值有限时）；
- 可解析为有限数值的输入必须返回该数值，其余（None、非法文本、nan/inf）回退默认值。
"""
from __future__ import annotations

import math
import os

from hypothesis import given, settings
from hypothesis import strategies as st

from src.utils.data_processing import env_float, env_int, safe_float

_finite_default = st.floats(min_value=-1e6, max_value=1e6, allow_nan=False, allow_infinity=False)
_text = st.text(max_size=24)
# os.environ 不接受内嵌 NUL，过滤掉以免测试自身在赋值处报错。
_env_text = st.text(max_size=24).filter(lambda s: "\x00" not in s)


def _expected(text: str, default: float) -> float:
    try:
        parsed = float(text)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


@given(value=_text, default=_finite_default)
@settings(max_examples=500, deadline=None)
def test_safe_float_text_is_finite_and_matches_parse(value, default):
    """任意文本输入不抛异常；可解析且有限则取该值，否则回退默认值。"""
    result = safe_float(value, default)
    assert math.isfinite(result)
    assert result == _expected(value, default)


@given(value=st.one_of(
    st.none(),
    st.integers(min_value=-10**9, max_value=10**9),
    st.floats(min_value=-1e12, max_value=1e12),
    st.just(float("nan")),
    st.just(float("inf")),
    st.just(float("-inf")),
    st.booleans(),
), default=_finite_default)
@settings(max_examples=400, deadline=None)
def test_safe_float_non_text_values(value, default):
    """None/数值/布尔/nan/inf 输入：结果始终有限，非有限值回退默认值。"""
    result = safe_float(value, default)
    assert math.isfinite(result)
    if value is None:
        assert result == default
    elif isinstance(value, float) and not math.isfinite(value):
        assert result == default
    else:
        assert result == float(value)


@given(raw=_env_text, default=_finite_default)
@settings(max_examples=300, deadline=None)
def test_env_float_matches_parse_or_default(raw, default):
    """环境变量文本可解析且有限时取其值，否则回退默认值，永不抛出。"""
    name = "DSA_PROP_TEST_FLOAT"
    old = os.environ.get(name)
    os.environ[name] = raw
    try:
        result = env_float(name, default)
    finally:
        if old is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = old
    assert math.isfinite(result)
    assert result == _expected(raw, default)


@given(raw=_env_text, default=st.integers(min_value=-10**6, max_value=10**6))
@settings(max_examples=300, deadline=None)
def test_env_int_matches_parse_or_default(raw, default):
    """环境变量整数解析：合法整数取其值，其余回退默认值。"""
    name = "DSA_PROP_TEST_INT"
    old = os.environ.get(name)
    os.environ[name] = raw
    try:
        result = env_int(name, default)
    finally:
        if old is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = old
    try:
        expected = int(raw)
    except ValueError:
        expected = default
    assert result == expected
