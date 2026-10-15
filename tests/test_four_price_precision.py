# -*- coding: utf-8 -*-
"""次日四价精度护栏单测：tick 半值向上吸附 / 涨跌停裁剪 / 高低包络 / 展示口径。"""

from __future__ import annotations

import math

import pytest

from src.services.kronos.service import _snap_to_tick, _tick_size_for
from src.services.quant.jiayi_composite_score import (
    _finalize_display_prices,
    predict_ohlc,
)


# ----------------------------------------------------------------------
# tick 吸附：半值向上（交易所口径），且不受二进制除法噪声影响
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        (12.345, 12.35),   # 半值 → 向上（旧实现 round() 半偶会得 12.34）
        (3.005, 3.01),     # 浮点除法噪声（300.49999…）→ 仍须向上
        (10.005, 10.01),
        (2.674, 2.67),
        (2.675, 2.68),     # 半值 → 向上
        (0.995, 1.00),
        (11.246, 11.25),
        (11.244, 11.24),
        (6.497, 6.50),
    ],
)
def test_snap_to_tick_uses_half_up(raw, expected):
    assert _snap_to_tick(raw, 0.01) == pytest.approx(expected, abs=1e-9)


def test_snap_to_tick_is_idempotent_and_handles_other_ticks():
    for value in (12.35, 3.01, 0.01, 1286.0):
        snapped = _snap_to_tick(value, 0.01)
        assert _snap_to_tick(snapped, 0.01) == pytest.approx(snapped, abs=1e-12)
    # 港股 0.001 网格（同一实现按 tick 参数工作）
    assert _snap_to_tick(11.2345, 0.001) == pytest.approx(11.235, abs=1e-9)
    # 非法 tick / 非法价格原样返回
    assert _snap_to_tick(11.234, 0) == 11.234
    assert math.isnan(_snap_to_tick(float("nan"), 0.01))


def test_tick_size_for_a_share_default():
    assert _tick_size_for("600519") == 0.01
    assert _tick_size_for("300750.SZ") == 0.01


# ----------------------------------------------------------------------
# 出库前护栏：tick + 涨跌停 + 高低包络
# ----------------------------------------------------------------------


def test_finalize_snaps_and_clamps_to_board_limit():
    price_open, price_high, price_low, price_close = _finalize_display_prices(
        "600519",
        1286.004,
        1300.0,   # 超过 +10% 上限 → 裁到 1414.60 以下（此处 1286×1.1=1414.6，未越界）
        1200.0,
        1286.006,
        prev_close=1286.0,
        name="贵州茅台",
    )
    assert price_open == pytest.approx(1286.0, abs=1e-9)
    assert price_close == pytest.approx(1286.01, abs=1e-9)
    assert price_low <= min(price_open, price_close)
    assert price_high >= max(price_open, price_close)


def test_finalize_clips_beyond_limit_and_keeps_ordering():
    open_, high, low, close = _finalize_display_prices(
        "600519",
        11.00,
        13.50,   # 主板 +10%：10.00 → 上限 11.00
        8.00,    # 下限 9.00
        9.00,
        prev_close=10.0,
        name="某主板股",
    )
    assert high == pytest.approx(11.00, abs=1e-9)
    assert low == pytest.approx(9.00, abs=1e-9)
    assert high >= max(open_, close) and low <= min(open_, close)


def test_finalize_respects_st_five_percent_band():
    _o, high, low, _c = _finalize_display_prices(
        "600519",
        10.00,
        10.90,
        9.10,
        10.00,
        prev_close=10.0,
        name="ST某某",
    )
    assert high == pytest.approx(10.50, abs=1e-9)
    assert low == pytest.approx(9.50, abs=1e-9)


def test_finalize_enforces_high_low_envelope():
    open_, high, low, close = _finalize_display_prices(
        "000001",
        11.25,
        11.20,   # high < open → 应被抬到 max(open, close)
        11.30,   # low > open → 应被压到 min(open, close)
        11.24,
        prev_close=11.27,
        name="平安银行",
    )
    assert high >= max(open_, close)
    assert low <= min(open_, close)
    assert high >= low


def test_finalize_never_fabricates_on_invalid_input():
    assert _finalize_display_prices("600519", None, 10.0, 9.0, 9.5) == (None, 10.0, 9.0, 9.5)
    o, h, low_v, c = _finalize_display_prices("600519", 10.0, float("nan"), 9.0, 9.5)
    assert o == 10.0 and low_v == 9.0 and c == 9.5 and math.isnan(h)
    assert _finalize_display_prices("600519", 10.0, 11.0, 0.0, 10.5) == (10.0, 11.0, 0.0, 10.5)


# ----------------------------------------------------------------------
# 展示口径：优先校准四价（可交易），原始值仍保留
# ----------------------------------------------------------------------


def _stub_summary() -> dict:
    return {
        "last_close": 11.27,
        "next_day_open": 11.26,
        "next_day_high": 11.33,
        "next_day_low": 11.13,
        "next_day_close": 11.25,
        "next_day_raw_open": 11.256,
        "next_day_raw_high": 11.332,
        "next_day_raw_low": 11.128,
        "next_day_raw_close": 11.254,
        "next_day_model_raw_open": 11.256,
        "next_day_model_raw_high": 11.332,
        "next_day_model_raw_low": 11.128,
        "next_day_model_raw_close": 11.254,
        "next_day_confidence": 61.0,
        "next_day_prob_up": 0.57,
    }


def _patch_engine(monkeypatch, summary: dict):
    import src.services.kronos.deterministic as det

    monkeypatch.setattr(
        det,
        "deterministic_forecast",
        lambda code, **kwargs: {
            "success": True,
            "summary": summary,
            "as_of_date": "2026-10-15",
            "next_trading_date": "2026-10-16",
        },
    )


def test_predict_ohlc_prefers_calibrated_and_stays_tradable(monkeypatch):
    _patch_engine(monkeypatch, _stub_summary())

    out = predict_ohlc("000001", tier="engine")

    assert out is not None
    assert out["open"] == pytest.approx(11.26, abs=1e-9)
    assert out["high"] == pytest.approx(11.33, abs=1e-9)
    assert out["low"] == pytest.approx(11.13, abs=1e-9)
    assert out["close"] == pytest.approx(11.25, abs=1e-9)
    for key in ("open", "high", "low", "close"):
        assert _snap_to_tick(out[key], 0.01) == pytest.approx(out[key], abs=1e-9), key
    assert out["high"] >= max(out["open"], out["close"])
    assert out["low"] <= min(out["open"], out["close"])
    # 原始值与校准值仍完整保留，供归因/回滚
    assert out["model_raw_close"] == pytest.approx(11.254, abs=1e-9)
    assert out["raw_close"] == pytest.approx(11.254, abs=1e-9)
    assert out["calibrated_close"] == pytest.approx(11.25, abs=1e-9)


def test_predict_ohlc_falls_back_to_raw_when_calibrated_missing(monkeypatch):
    summary = _stub_summary()
    for key in ("next_day_open", "next_day_high", "next_day_low", "next_day_close"):
        summary.pop(key)
    _patch_engine(monkeypatch, summary)

    out = predict_ohlc("000001", tier="engine")

    assert out is not None
    # 回退到路径原始值，但仍必须过 tick 吸附与包络
    assert out["open"] == pytest.approx(11.26, abs=1e-9)
    assert out["close"] == pytest.approx(11.25, abs=1e-9)
    for key in ("open", "high", "low", "close"):
        assert _snap_to_tick(out[key], 0.01) == pytest.approx(out[key], abs=1e-9), key


def test_predict_ohlc_clamps_prices_beyond_limit(monkeypatch):
    summary = _stub_summary()
    summary.update(
        {
            "last_close": 10.0,
            "next_day_open": 10.99,
            "next_day_high": 12.60,   # 远超 +10% 上限 11.00
            "next_day_low": 7.90,     # 低于 -10% 下限 9.00
            "next_day_close": 10.50,
        }
    )
    _patch_engine(monkeypatch, summary)

    out = predict_ohlc("600519", tier="engine")

    assert out is not None
    assert out["high"] <= 11.00 + 1e-9
    assert out["low"] >= 9.00 - 1e-9
