# -*- coding: utf-8 -*-
"""价格限制与 tick 吸附的属性测试（Hypothesis）。

覆盖三条已修复缺陷对应的不变量：
- tick 吸附半值向上、幂等、单调（``_snap_to_tick``）；
- 预测涨跌幅上限收紧规则与 0.001 下限（``effective_prediction_limit_rate``）；
- 区间裁剪的边界包含、顺序无关与幂等（``clip_interval_to_price_limits``）。
"""
from __future__ import annotations

import math

from hypothesis import assume, given, settings
from hypothesis import strategies as st

from src.core import price_limit as pl
from src.services.kronos.service import _snap_to_tick

_pos = st.floats(min_value=0.01, max_value=10000.0, allow_nan=False, allow_infinity=False)
_rate = st.floats(min_value=0.001, max_value=0.5, allow_nan=False, allow_infinity=False)
_vol = st.one_of(st.none(), st.floats(min_value=0.0, max_value=2.0, allow_nan=False, allow_infinity=False))


@given(price=_pos, tick=st.sampled_from([0.001, 0.005, 0.01, 0.1]))
@settings(max_examples=400, deadline=None)
def test_snap_is_idempotent_and_on_grid(price, tick):
    """吸附结果落在 tick 网格上，且二次吸附不再变化。"""
    once = _snap_to_tick(price, tick)
    twice = _snap_to_tick(once, tick)
    assert once == twice
    units = round(once / tick)
    assert abs(once - units * tick) < 1e-6


@given(price=_pos, tick=st.sampled_from([0.001, 0.005, 0.01]))
@settings(max_examples=300, deadline=None)
def test_snap_error_within_half_tick(price, tick):
    """吸附误差不超过半个 tick，且结果非负。"""
    snapped = _snap_to_tick(price, tick)
    assert snapped >= 0
    assert abs(snapped - price) <= tick / 2 + 1e-9


@given(k=st.integers(min_value=0, max_value=10000), tick=st.sampled_from([0.01, 0.1]))
@settings(max_examples=200, deadline=None)
def test_snap_half_tie_rounds_up(k, tick):
    """恰好半值必须向上进位（修复前内置 round 会向下/半偶）。"""
    from decimal import Decimal

    mid = float(Decimal(str(k)) * Decimal(str(tick)) + Decimal(str(tick)) / 2)
    assert _snap_to_tick(mid, tick) == float((Decimal(str(k)) + 1) * Decimal(str(tick)))


@given(price=st.one_of(st.just(float("nan")), st.just(float("inf")), st.just(float("-inf")), st.just(0.0)))
def test_snap_non_finite_or_zero_tick_is_identity(price):
    """非有限价格原样返回；tick<=0 时原样返回。"""
    assert math.isnan(_snap_to_tick(price, 0.01)) == math.isnan(price) or _snap_to_tick(price, 0.01) == price
    assert _snap_to_tick(10.0, 0.0) == 10.0
    assert _snap_to_tick(10.0, -0.01) == 10.0


@given(rate=st.one_of(st.none(), _rate, st.floats(min_value=-1.0, max_value=0.0, allow_nan=False)),
       vol=_vol)
@settings(max_examples=400, deadline=None)
def test_effective_rate_floor_and_bounds(rate, vol):
    """None/非正上限返回 None；有效上限始终 ≥0.001，且不超过 max(上限, 0.001)。"""
    result = pl.effective_prediction_limit_rate(rate, vol)
    if rate is None or rate <= 0:
        assert result is None
    else:
        assert result >= 0.001
        assert result <= max(float(rate), 0.001) + 1e-12


@given(rate=_rate, low=st.floats(min_value=0.0, max_value=1.0, allow_nan=False),
       high=st.floats(min_value=0.5, max_value=2.0, allow_nan=False))
@settings(max_examples=300, deadline=None)
def test_effective_rate_is_monotone_in_volatility(rate, low, high):
    """真实方向：波动率越高，允许的日内上限只会放宽（低波动才收紧），不会反向。

    反例记录（2026-12-28 由 Hypothesis 给出）：rate=0.5、vol=0.125 时有效上限为
    min(0.5, 0.375)=0.375，vol=1.0 时回到 min(0.5, 3.0)=0.5。函数是「波动率缩放上限」，
    不是「波动率越高越收紧」——后者是错误直觉，不能作为不变量。
    """
    assume(low <= high)
    r_low = pl.effective_prediction_limit_rate(rate, low)
    r_high = pl.effective_prediction_limit_rate(rate, high)
    assert r_high >= r_low - 1e-12


@given(prev=st.floats(min_value=0.1, max_value=1000.0, allow_nan=False),
       a=st.floats(min_value=0.0, max_value=3000.0, allow_nan=False),
       b=st.floats(min_value=0.0, max_value=3000.0, allow_nan=False),
       rate=_rate,
       horizon=st.integers(min_value=1, max_value=10))
@settings(max_examples=500, deadline=None)
def test_clip_is_ordered_idempotent_and_symmetric(prev, a, b, rate, horizon):
    """裁剪结果有序、幂等，且与输入端点顺序无关；结果落在合法包络内且不低于 0.01。"""
    lo1, hi1 = pl.clip_interval_to_price_limits(a, b, prev_close=prev, days_ahead=horizon, limit_rate=rate)
    lo2, hi2 = pl.clip_interval_to_price_limits(b, a, prev_close=prev, days_ahead=horizon, limit_rate=rate)
    assert (lo1, hi1) == (lo2, hi2)
    assert lo1 <= hi1
    again = pl.clip_interval_to_price_limits(lo1, hi1, prev_close=prev, days_ahead=horizon, limit_rate=rate)
    assert again == (lo1, hi1)

    upper_cap = prev * ((1.0 + rate) ** horizon)
    lower_cap = max(0.01, prev * ((1.0 - rate) ** horizon))
    assert lo1 >= lower_cap - 1e-9
    assert hi1 <= upper_cap + 1e-9
    assert lo1 >= 0.01


@given(a=st.floats(min_value=0.0, max_value=3000.0, allow_nan=False),
       b=st.floats(min_value=0.0, max_value=3000.0, allow_nan=False),
       prev=st.floats(min_value=0.1, max_value=1000.0, allow_nan=False),
       horizon=st.integers(min_value=1, max_value=5))
@settings(max_examples=300, deadline=None)
def test_clip_without_rate_is_identity(a, b, prev, horizon):
    """无涨跌幅限制（rate=None）时区间原样返回。"""
    assert pl.clip_interval_to_price_limits(a, b, prev_close=prev, days_ahead=horizon, limit_rate=None) == (float(a), float(b))


def test_new_listing_window_contract():
    """创业板/科创板前 5 日、北交所首日不设涨跌幅；窗口外回退板块上限。"""
    assert pl.price_limit_for_new_listing("300750", 5) is None
    assert pl.price_limit_for_new_listing("300750", 6) == 0.2
    assert pl.price_limit_for_new_listing("688981", 1) is None
    assert pl.price_limit_for_new_listing("830799", 1) is None
    assert pl.price_limit_for_new_listing("600519", 2) == 0.1
    assert pl.price_limit_for_new_listing("600519", None) == 0.1
