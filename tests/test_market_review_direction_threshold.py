# -*- coding: utf-8 -*-
"""Regression coverage for calibrated market-review direction thresholds."""

from src.services.market_review_service import _direction_label


def test_direction_labels_use_calibrated_neutral_band() -> None:
    assert _direction_label(0.08) == "看多"
    assert _direction_label(-0.08) == "看空"
    assert _direction_label(0.079) == "震荡"
    assert _direction_label(-0.079) == "震荡"
