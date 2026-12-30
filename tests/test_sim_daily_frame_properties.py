# -*- coding: utf-8 -*-
"""模拟盘日线归一化 ``normalize_daily_frame`` 的属性测试（Hypothesis）。

对应历史修复「历史 OHLC 行过滤非有限、非正值和开高低收不自洽记录」：
- 输出行必须满足 high ≥ max(open, close)、low ≤ min(open, close)、high ≥ low、价格全部有限且为正；
- 不静默修补：输出每一行都必须原样来自输入，不能出现被改写过的价格；
- 日期严格升序且唯一；空输入返回固定列的空表；重复归一化幂等。
"""
from __future__ import annotations

import math

import pandas as pd
from hypothesis import given, settings
from hypothesis import strategies as st

from src.sim_trading.pricing import normalize_daily_frame

_COLUMNS = ["date", "open", "high", "low", "close", "volume"]
_price = st.one_of(
    st.floats(min_value=-5.0, max_value=-0.01, allow_nan=False),
    st.just(0.0),
    st.floats(min_value=0.01, max_value=1000.0, allow_nan=False),
    st.just(float("nan")),
    st.just(float("inf")),
)


@st.composite
def _frames(draw):
    rows = []
    for _ in range(draw(st.integers(min_value=0, max_value=20))):
        day = draw(st.integers(min_value=0, max_value=10))
        a, b = draw(_price), draw(_price)
        lo, hi = (a, b) if a <= b else (b, a)
        if draw(st.booleans()):
            # 自洽的一行：open/close 落在 [lo, hi] 内
            mid = draw(_price)
            open_px = min(max(mid, lo), hi) if math.isfinite(mid) else lo
            close_px = min(max(draw(_price), lo), hi)
            high, low = hi, lo
        else:
            open_px, close_px = draw(_price), draw(_price)
            high, low = draw(_price), draw(_price)
        rows.append({
            "date": pd.Timestamp("2026-01-01") + pd.Timedelta(days=day),
            "open": open_px, "high": high, "low": low, "close": close_px,
            "volume": draw(st.one_of(st.just(float("nan")), st.floats(min_value=0, max_value=1e8))),
        })
    return pd.DataFrame(rows, columns=_COLUMNS)


@given(frame=_frames())
@settings(max_examples=250, deadline=None)
def test_normalized_rows_are_valid_and_unmodified(frame):
    """输出行满足 OHLC 物理约束，且每一行的价格元组都能在输入中原样找到。"""
    result = normalize_daily_frame(frame)
    assert list(result.columns) == _COLUMNS

    input_tuples = {
        (r.date, r.open, r.high, r.low, r.close) for r in frame.itertuples(index=False)
    }
    for row in result.itertuples(index=False):
        prices = (row.open, row.high, row.low, row.close)
        assert all(math.isfinite(p) and p > 0 for p in prices)
        assert row.high >= max(row.open, row.close)
        assert row.low <= min(row.open, row.close)
        assert row.high >= row.low
        assert (row.date, row.open, row.high, row.low, row.close) in input_tuples
        assert math.isfinite(row.volume)


@given(frame=_frames())
@settings(max_examples=200, deadline=None)
def test_normalized_dates_sorted_unique_and_idempotent(frame):
    """日期严格升序且唯一；重复归一化不改变结果。"""
    once = normalize_daily_frame(frame)
    dates = list(once["date"])
    assert dates == sorted(dates)
    assert len(dates) == len(set(dates))

    twice = normalize_daily_frame(once)
    # 空结果二次归一走早退分支，date 列为 object dtype；这里只约束值与列集合幂等。
    pd.testing.assert_frame_equal(once, twice, check_dtype=False)


def test_infinite_price_rows_are_dropped():
    """回归：inf 价格此前能通过 ``> 0`` 判断泄漏进结果（2026-12-28 由 Hypothesis 找到）。"""
    frame = pd.DataFrame([
        {"date": "2026-01-01", "open": 1.0, "high": float("inf"), "low": 1.0, "close": 1.0, "volume": 100},
        {"date": "2026-01-02", "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.05, "volume": 100},
    ])
    result = normalize_daily_frame(frame)
    assert len(result) == 1
    assert result.iloc[0]["date"] == pd.Timestamp("2026-01-02")


def test_empty_and_invalid_inputs_return_fixed_columns():
    """None、非 DataFrame、空表都返回固定列的空表。"""
    for value in (None, [], pd.DataFrame()):
        result = normalize_daily_frame(value)
        assert list(result.columns) == _COLUMNS
        assert result.empty
