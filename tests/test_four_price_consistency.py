# -*- coding: utf-8 -*-
"""四价（Kronos 融合口径）与涨停概率（打板分类口径）的一致性标注。"""
from __future__ import annotations

from src.services.short_term_review_service import evaluate_four_price_consistency


def _pred(prev, o, h, low, c):
    return {"prev_close": prev, "open": o, "high": h, "low": low, "close": c}


def test_conflict_when_strong_prob_but_predicted_close_below_prev_close():
    res = evaluate_four_price_consistency(
        code="600000", name="浦发银行", limit_up_prob=90.0,
        prediction=_pred(10.0, 10.1, 10.6, 9.9, 9.8),
    )
    assert res is not None
    assert res["level"] == "conflict"
    assert res["pred_close_pct"] == -2.0
    assert res["limit_up_price"] == 11.0
    assert res["reaches_limit_up"] is False


def test_conflict_when_weak_prob_but_predicted_close_reaches_limit_up():
    res = evaluate_four_price_consistency(
        code="600000", name="浦发银行", limit_up_prob=10.0,
        prediction=_pred(10.0, 10.5, 11.0, 10.4, 11.0),
    )
    assert res is not None
    assert res["level"] == "conflict"
    assert res["reaches_limit_up"] is True


def test_weak_when_strong_prob_but_high_below_limit_up():
    res = evaluate_four_price_consistency(
        code="600000", name="浦发银行", limit_up_prob=65.0,
        prediction=_pred(10.0, 10.2, 10.6, 10.0, 10.5),
    )
    assert res is not None
    assert res["level"] == "weak"
    assert res["reaches_limit_up"] is False
    assert res["note"]


def test_no_flag_when_strong_prob_and_high_reaches_limit_up():
    res = evaluate_four_price_consistency(
        code="600000", name="浦发银行", limit_up_prob=80.0,
        prediction=_pred(10.0, 10.6, 11.0, 10.5, 10.9),
    )
    assert res is not None
    assert res["level"] is None
    assert res["reaches_limit_up"] is True
    assert res["note"] == ""


def test_st_band_uses_five_percent():
    res = evaluate_four_price_consistency(
        code="600000", name="*ST测试", limit_up_prob=80.0,
        prediction=_pred(10.0, 10.4, 10.55, 10.3, 10.5),
    )
    assert res is not None
    assert res["limit_up_price"] == 10.5
    assert res["reaches_limit_up"] is True
    assert res["level"] is None


def test_returns_none_without_usable_inputs():
    pred = _pred(10.0, 10.0, 10.0, 10.0, 10.0)
    assert evaluate_four_price_consistency(code="600000", limit_up_prob=None, prediction=pred) is None
    assert evaluate_four_price_consistency(code="600000", limit_up_prob=50.0, prediction=None) is None
    # 非 A 股无涨跌停口径 → 不产出标注
    assert evaluate_four_price_consistency(code="00700", name="腾讯", limit_up_prob=50.0, prediction=pred) is None
    # 缺昨收 → 无法定位涨停价
    assert evaluate_four_price_consistency(
        code="600000", limit_up_prob=50.0, prediction={"open": 10.0, "close": 10.0},
    ) is None
