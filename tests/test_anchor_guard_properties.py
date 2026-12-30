# -*- coding: utf-8 -*-
"""``anchor_guard.check_anchor`` 的属性测试（Hypothesis）。

把「锚点校验」从示例用例升级为对输入空间的量化约束：
- fail-open：取不到/拿不到合法真实收盘时一律放行；
- 非法锚点：非正、非有限、不可解析的锚点一律拒绝；
- 有效容差：判定阈值实际是 ``max(容差%, 0.02 元 / 真实收盘)``，不是纯 0.5%；
- 单调性：固定真实收盘时，锚点离它越远，判定只会从 ok 变为 stale，不会反向；
- 方向性：偏离百分比的符号与 ``anchor - actual`` 一致。
"""
from __future__ import annotations

import math

from hypothesis import given, settings
from hypothesis import strategies as st

from src.services.kronos import anchor_guard as guard

_pos_price = st.floats(min_value=0.01, max_value=1e6, allow_nan=False, allow_infinity=False)
_any_price = st.one_of(
    st.floats(min_value=-1e6, max_value=1e6, allow_nan=False, allow_infinity=False),
    st.just(float("nan")),
    st.just(float("inf")),
    st.just(float("-inf")),
)


@given(anchor=_pos_price, actual=_any_price)
@settings(max_examples=300, deadline=None)
def test_fail_open_when_actual_unavailable_or_invalid(anchor, actual):
    """真实收盘缺失、非正或非有限时，check_anchor 必须放行（ok=True）。"""
    if actual is None or not math.isfinite(actual) or actual <= 0:
        result = guard.check_anchor(anchor, actual)
        assert result.ok is True
        assert result.reason in ("unverifiable",)


@given(anchor=_any_price, actual=_pos_price)
@settings(max_examples=300, deadline=None)
def test_invalid_anchor_rejected(anchor, actual):
    """锚点非正或非有限时，必须返回 anchor_invalid 且 ok=False。"""
    if not math.isfinite(anchor) or anchor <= 0:
        result = guard.check_anchor(anchor, actual)
        assert result.ok is False
        assert result.reason == "anchor_invalid"


@given(anchor=_pos_price, actual=_pos_price)
@settings(max_examples=500, deadline=None)
def test_stale_iff_beyond_effective_tolerance(anchor, actual):
    """判定规则：偏离同时超过相对容差与 0.02 元绝对下限才 stale。"""
    result = guard.check_anchor(anchor, actual)
    diff = abs(anchor - actual)
    deviation_pct = abs(anchor - actual) / actual * 100.0
    expected_stale = diff > guard.MIN_ABS_DIFF and deviation_pct > guard.anchor_tolerance_pct()
    assert result.ok is (not expected_stale)
    assert result.reason == ("anchor_stale" if expected_stale else "ok")


@given(actual=st.floats(min_value=0.01, max_value=4.0, allow_nan=False, allow_infinity=False))
@settings(max_examples=200, deadline=None)
def test_effective_tolerance_is_not_always_half_percent(actual):
    """反例：低价股的有效容差被 0.02 元绝对下限抬高，可能远大于 0.5%。

    例如真实收盘 0.50 元时，锚点 0.48 元偏离 4% 仍判 ok——这是代码注释
    明确接受的设计（避免把分位舍入当陈旧），但「容差 0.5%」的直觉并不成立。
    """
    anchor = actual * 0.98  # 偏离 2%
    if abs(anchor - actual) <= guard.MIN_ABS_DIFF:
        result = guard.check_anchor(anchor, actual)
        assert result.ok is True


@given(actual=st.floats(min_value=0.01, max_value=100.0, allow_nan=False, allow_infinity=False),
       low=st.floats(min_value=0.01, max_value=10.0, allow_nan=False, allow_infinity=False),
       high=st.floats(min_value=11.0, max_value=1000.0, allow_nan=False, allow_infinity=False))
@settings(max_examples=300, deadline=None)
def test_stale_is_monotone_with_distance(actual, low, high):
    """固定真实收盘：若较近的锚点已判 stale，则更远的锚点也必须 stale。"""
    if not (low < actual < high):
        return
    near_low = guard.check_anchor(low, actual)
    far_low = guard.check_anchor(actual * 0.1, actual)
    near_high = guard.check_anchor(high, actual)
    far_high = guard.check_anchor(actual * 10.0, actual)
    if near_low.reason == "anchor_stale":
        assert far_low.reason == "anchor_stale"
    if near_high.reason == "anchor_stale":
        assert far_high.reason == "anchor_stale"


@given(anchor=_pos_price, actual=_pos_price)
@settings(max_examples=300, deadline=None)
def test_deviation_sign_matches_direction(anchor, actual):
    """偏离百分比符号与 anchor-actual 方向一致（ok 与 unverifiable 也带符号）。"""
    result = guard.check_anchor(anchor, actual)
    if anchor > actual:
        assert result.deviation_pct is None or result.deviation_pct >= 0
    elif anchor < actual:
        assert result.deviation_pct is None or result.deviation_pct <= 0


def test_boundary_asymmetry_is_documented():
    """边界反例：校验以真实收盘为分母，对调参数后判定可能不同。

    (1000, 995) 偏离 0.5025% 判 stale；(995, 1000) 偏离 -0.5% 判 ok。
    这是相对真实收盘计偏离的自然结果，调用方不能假设「对称」。
    """
    assert guard.check_anchor(1000.0, 995.0).ok is False
    assert guard.check_anchor(995.0, 1000.0).ok is True
