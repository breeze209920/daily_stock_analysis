# -*- coding: utf-8 -*-
"""展示四价的涨跌停兜底：把四价钳到 [跌停, 涨停]，且不越界、不破坏四价有序。"""
from __future__ import annotations

from src.services.quant.jiayi_composite_score import _clip_display_to_price_limits


def test_clips_four_prices_into_band_and_recomputes_change():
    pred = {
        "prev_close": 10.0,
        "open": 10.2,
        "high": 12.5,
        "low": 8.0,
        "close": 11.8,
        "change_pct": 18.0,
    }
    out = _clip_display_to_price_limits(pred, limit_rate=0.10, prev_close=10.0)

    assert out["high"] == 11.0
    assert out["low"] == 9.0
    assert out["close"] == 11.0
    assert out["open"] == 10.2
    # 收盘被改动 → 涨跌幅重算
    assert out["change_pct"] == 10.0
    # 原字典不被就地修改（展示层不得污染对照字段）
    assert pred["high"] == 12.5 and pred["close"] == 11.8
    # 有序性保持
    assert out["low"] <= out["open"] <= out["close"] <= out["high"]


def test_no_limit_rate_returns_unchanged():
    pred = {"prev_close": 10.0, "open": 10.0, "high": 13.0, "low": 7.0, "close": 12.0}
    assert _clip_display_to_price_limits(pred, limit_rate=None, prev_close=10.0) == pred
    assert _clip_display_to_price_limits(None, limit_rate=0.10, prev_close=10.0) is None


def test_falls_back_to_pred_prev_close_when_not_passed_explicitly():
    pred = {"prev_close": 10.0, "open": 10.0, "high": 13.0, "low": 7.0, "close": 12.0}
    out = _clip_display_to_price_limits(pred, limit_rate=0.10, prev_close=None)
    assert out["high"] == 11.0 and out["low"] == 9.0


def test_missing_prev_close_returns_unchanged():
    pred = {"open": 10.0, "high": 13.0, "low": 7.0, "close": 12.0}
    assert _clip_display_to_price_limits(pred, limit_rate=0.10, prev_close=None) == pred


def test_st_band_is_five_percent():
    pred = {"prev_close": 10.0, "open": 10.0, "high": 10.9, "low": 9.1, "close": 10.8}
    out = _clip_display_to_price_limits(pred, limit_rate=0.05, prev_close=10.0)

    assert out["high"] == 10.5
    assert out["low"] == 9.5
    assert out["close"] == 10.5
