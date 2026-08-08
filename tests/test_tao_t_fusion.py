# -*- coding: utf-8 -*-
"""Unit tests for the Kronos-driven T0 fusion engine (tao_t_fusion)."""

from __future__ import annotations

from src.core.tao_t_fusion import fuse_taot_signals, _ma_alignment


def _kronos(**overrides):
    base = {
        "next_day_gap_pct": 0.8,
        "max_intraday_amplitude_pct": 4.2,
        "up_ratio": 68.0,
        "direction": "up",
        "confidence": 72.0,
        "dispersion_pct": 3.1,
        "last_close": 10.0,
        "pred_max_close": 10.6,
        "pred_min_close": 9.8,
    }
    base.update(overrides)
    return base


def _realtime(**overrides):
    base = {
        "current_price": 9.9,
        "vwap": 10.02,
        "rsi": 34.0,
        "volume_ratio": 1.8,
        "intraday_amplitude_pct": 3.5,
        "change_pct": -1.2,
        "ma5": 10.1,
        "ma10": 10.05,
        "ma20": 10.0,
        "market_phase": "intraday",
    }
    base.update(overrides)
    return base


def test_bullish_alignment_yields_positive_t():
    res = fuse_taot_signals(_kronos(), _realtime())
    assert res["taot_score"] >= 65
    assert res["direction"].startswith("正T")
    assert res["suggestion"] == "适合做正T"
    # 关键价位必须可执行：低吸 < 现价，目标 > 低吸，止损 < 低吸
    levels = res["key_levels"]
    assert levels["entry_low"] < levels["entry_high"]
    assert levels["target_price"] > levels["entry_low"]
    assert levels["stop_loss"] < levels["entry_low"]
    assert "reasons" in res and res["reasons"]


def test_bearish_alignment_yields_reverse_t():
    res = fuse_taot_signals(
        _kronos(up_ratio=30.0, direction="down", next_day_gap_pct=-1.2),
        _realtime(current_price=10.4, vwap=10.1, rsi=72.0, volume_ratio=2.2, change_pct=2.8),
    )
    assert res["taot_score"] <= 35
    assert res["direction"].startswith("反T")
    assert res["suggestion"] == "适合做反T"
    levels = res["key_levels"]
    # 反T 关键价位：高抛 > 接回，止损 > 高抛（反T 无 entry_low/entry_high）
    assert levels["sell_high"] > levels["buy_back"]
    assert levels["stop_loss"] > levels["sell_high"]
    assert levels["target_price"] == levels["buy_back"]


def test_insufficient_amplitude_forbids_t():
    res = fuse_taot_signals(
        _kronos(max_intraday_amplitude_pct=1.2),
        _realtime(intraday_amplitude_pct=0.8),
    )
    assert res["taot_score"] == 0
    assert res["direction"] == "none"
    assert res["suggestion"] == "严禁做T"
    assert res["risk_threshold"] == "N/A"


def test_conflict_signals_yield_watch():
    # 预测偏多但现价已到预测上沿且超买 → 分歧，应观望
    res = fuse_taot_signals(
        _kronos(up_ratio=65.0, pred_max_close=10.1, pred_min_close=9.95),
        _realtime(current_price=10.09, vwap=9.98, rsi=78.0, volume_ratio=0.4),
    )
    assert 35 < res["taot_score"] < 65
    assert res["direction"].startswith("观望")
    assert res["suggestion"] == "观望为主"


def test_low_confidence_downweights():
    high_conf = fuse_taot_signals(_kronos(confidence=80.0), _realtime())
    low_conf = fuse_taot_signals(_kronos(confidence=35.0), _realtime())
    assert low_conf["taot_score"] < high_conf["taot_score"]


def test_high_dispersion_downweights():
    low_disp = fuse_taot_signals(_kronos(dispersion_pct=2.0), _realtime())
    high_disp = fuse_taot_signals(_kronos(dispersion_pct=12.0), _realtime())
    assert high_disp["taot_score"] < low_disp["taot_score"]


def test_empty_inputs_do_not_crash():
    res = fuse_taot_signals({}, {})
    assert res["taot_score"] == 50.0
    assert res["direction"].startswith("观望")
    assert res["key_levels"]["vwap"] >= 0


def test_metrics_used_are_reported():
    res = fuse_taot_signals(_kronos(), _realtime())
    metrics = res["metrics_used"]
    assert metrics["pred_up_ratio"] == 68.0
    assert metrics["realtime_rsi"] == 34.0
    assert metrics["realtime_volume_ratio"] == 1.8
    assert metrics["effective_amplitude_pct"] == 4.2
    assert metrics["market_phase"] == "intraday"


def test_ma_alignment_classification():
    assert _ma_alignment(10.2, 10.1, 10.0) == "多头排列"
    assert _ma_alignment(9.8, 9.9, 10.0) == "空头排列"
    assert _ma_alignment(10.001, 10.0, 10.0) == "均线粘合"
    assert _ma_alignment(0, 0, 0) == "无序排列"
