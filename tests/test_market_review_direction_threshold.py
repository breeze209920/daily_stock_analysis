# -*- coding: utf-8 -*-
"""Regression coverage for calibrated market-review direction thresholds."""

import pytest

from src.services.market_review_service import (
    DEGRADED_DIRECTION_FACTOR,
    DEGRADED_SCORE_CAP,
    SHORT_TERM_WEIGHTS,
    _direction_label,
    _fuse_evidence,
    _normalized_score,
)


def test_direction_labels_use_calibrated_neutral_band() -> None:
    assert _direction_label(0.08) == "看多"
    assert _direction_label(-0.08) == "看空"
    assert _direction_label(0.079) == "震荡"
    assert _direction_label(-0.079) == "震荡"


def test_degraded_gate_caps_extreme_score_and_raises_direction_bar() -> None:
    """降级运行不得输出极端分值（2026-10-08 事故回归）。

    实况：2026-10-08 个股池为空 → 降级为蓝筹技术面初筛，资讯/价值维度全缺，
    basis 由 0.65 掉到 0.50，同一份技术面偏离被放大 1.3~2 倍。
    """
    # 000333：tech=29 → 加权和 -0.21（=0.50 × -0.42）
    weighted, basis = _fuse_evidence(29.0, None, None, SHORT_TERM_WEIGHTS)
    assert basis == pytest.approx(0.50)
    assert weighted == pytest.approx(-0.21, abs=1e-9)

    # 无门禁：分值被重归一化放大到 -0.42（满格技术偏离）
    assert _normalized_score(weighted, basis) == pytest.approx(-0.42)
    # 有门禁：封顶到 -0.15，方向仍保留（|加权和| 0.21 > 0.08×2=0.16，属强证据）
    assert _normalized_score(weighted, basis, cap=DEGRADED_SCORE_CAP) == pytest.approx(-0.15)
    assert _direction_label(weighted, threshold_scale=DEGRADED_DIRECTION_FACTOR) == "看空"


def test_degraded_gate_suppresses_weak_direction() -> None:
    """降级日弱证据不再给方向：002594(tech=39)/000858(tech=59) 由方向信号降为震荡。"""
    weak_bear, basis_b = _fuse_evidence(39.0, None, None, SHORT_TERM_WEIGHTS)
    weak_bull, basis_u = _fuse_evidence(59.0, None, None, SHORT_TERM_WEIGHTS)
    assert weak_bear == pytest.approx(-0.11, abs=1e-9)
    assert weak_bull == pytest.approx(0.09, abs=1e-9)

    assert _direction_label(weak_bear) == "看空"
    assert _direction_label(weak_bull) == "看多"

    assert _direction_label(weak_bear, threshold_scale=DEGRADED_DIRECTION_FACTOR) == "震荡"
    assert _direction_label(weak_bull, threshold_scale=DEGRADED_DIRECTION_FACTOR) == "震荡"
    # 封顶后仍在中性带内
    assert abs(_normalized_score(weak_bear, basis_b, cap=DEGRADED_SCORE_CAP)) <= DEGRADED_SCORE_CAP
    assert abs(_normalized_score(weak_bull, basis_u, cap=DEGRADED_SCORE_CAP)) <= DEGRADED_SCORE_CAP


def test_gate_is_inert_when_not_degraded() -> None:
    """非降级运行必须与历史行为逐位一致（cap=1.0 / scale=1.0）。"""
    for tech in (10.0, 29.0, 50.0, 59.0, 90.0):
        weighted, basis = _fuse_evidence(tech, None, None, SHORT_TERM_WEIGHTS)
        assert _normalized_score(weighted, basis) == _normalized_score(
            weighted, basis, cap=1.0
        )
        assert _direction_label(weighted) == _direction_label(weighted, threshold_scale=1.0)
