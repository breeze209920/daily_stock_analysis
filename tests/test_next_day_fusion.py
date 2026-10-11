# -*- coding: utf-8 -*-
"""次日融合：综合研判支持门控、veto 上限与修正量纲测试。"""
from __future__ import annotations

from src.services.quant import next_day_fusion as f


def test_comprehensive_support_high_confidence_full_gate():
    info = f.compute_comprehensive_support({
        "overall": {"score": 70.0, "coverage": 0.9, "confidence": "high"},
        "recommendation": {},
    })
    assert info["used"] is True
    assert info["gate"] == 1.0
    assert abs(info["gated_support"] - 0.4) < 1e-6


def test_comprehensive_support_low_coverage_is_gated_out():
    info = f.compute_comprehensive_support({
        "overall": {"score": 70.0, "coverage": 0.2, "confidence": "low"},
        "recommendation": {},
    })
    assert info["used"] is False
    assert info["gated_support"] == 0.0


def test_comprehensive_support_baseline_centering_removes_bias():
    info = f.compute_comprehensive_support(
        {"overall": {"score": 45.0, "coverage": 0.64, "confidence": "medium"}},
        baseline_score=45.1,
    )
    # 与当日候选池均值几乎持平时，支持度应接近 0，而不是被绝对 50 分判成偏空。
    assert abs(info["support"]) < 0.01


def test_veto_caps_upward_adjustment():
    fused = f.fuse_next_day(
        model_raw={"open": 10.0, "high": 10.5, "low": 9.8, "close": 10.0},
        prev_close=10.0, atr_pct=3.0,
        market_support=1.0, news_impact=1.0,
        vetoes=["测试硬风险"],
    )
    assert fused["ok"] is True
    assert fused["adjust_pct"] == 0.0


def test_fuse_adjustment_uses_atr_scale():
    fused = f.fuse_next_day(
        model_raw={"open": 10.0, "high": 10.5, "low": 9.8, "close": 10.0},
        prev_close=10.0, atr_pct=3.0,
        market_support=1.0, news_impact=0.0,
    )
    # combined = 0.6；adjust = 0.6 × 0.3 × 3.0 = 0.54%
    assert abs(fused["adjust_pct"] - 0.54) < 1e-6
    assert fused["fused_close"] > 10.0
    assert fused["fused_high"] >= fused["fused_close"] >= fused["fused_low"]


def test_fuse_clips_to_board_price_limit():
    fused = f.fuse_next_day(
        model_raw={"open": 12.0, "high": 13.5, "low": 8.0, "close": 12.5},
        prev_close=10.0, atr_pct=5.0,
        market_support=1.0, news_impact=1.0,
        limit_rate=0.10,
    )
    assert fused["fused_high"] <= 11.0 + 1e-9
    assert fused["fused_low"] >= 9.0 - 1e-9
    assert fused["fused_low"] <= min(fused["fused_open"], fused["fused_close"]) <= max(
        fused["fused_open"], fused["fused_close"]
    ) <= fused["fused_high"]


def test_compose_momentum_uses_path_calibrated_base():
    """涨停/连板 regime 必须用「路径校准值（含漂移）」作融合基准，而不是原始均值回归值。"""
    from src.services.quant.jiayi_composite_score import compose

    pred = {
        "open": 27.8, "high": 28.4, "low": 25.5, "close": 26.0,
        "model_raw_open": 27.8, "model_raw_high": 28.4,
        "model_raw_low": 25.5, "model_raw_close": 26.0,
        "raw_open": 29.3, "raw_high": 30.0, "raw_low": 27.2, "raw_close": 28.4,
        "calibrated_open": 28.9, "calibrated_high": 30.0,
        "calibrated_low": 27.0, "calibrated_close": 28.8,
        "prev_close": 28.9,
        "source": "panel",
        "as_of_date": "2026-10-09",
        "target_date": "2026-10-12",
        "regime": {"limit_up_count": 1, "is_limit_up": True, "vol_bucket": "high"},
    }

    item = compose(code="300530", name="领湃科技", pred=pred)
    payload = item.get("prediction") or {}

    assert (payload.get("fusion") or {}).get("base_source") == "path_calibrated_momentum"
    assert payload.get("close") == 28.4
