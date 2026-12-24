# -*- coding: utf-8 -*-
"""涨停梯队外提后的模块级纯 helper 细粒度单元测试（P1-4 推广）。

与 ``test_limit_up_ladder_characterization.py`` 的端到端 golden 快照网互补：
本文件直接对 6 个外提后的纯函数（_ladder_num / _ladder_seal_time /
_ladder_score / _ladder_hist_prior / _ladder_factor_multiplier /
_ladder_limit_up_prob）的边界与关键分支逐一验证，巩固拆分成果。
"""

from __future__ import annotations

import pytest

from src.services import short_term_review_service as svc


def test_ladder_num_handles_nan_and_invalid():
    assert svc._ladder_num("12.5") == 12.5
    assert svc._ladder_num(3) == 3.0
    assert svc._ladder_num(float("nan")) is None
    assert svc._ladder_num(None) is None
    assert svc._ladder_num("abc") is None


@pytest.mark.parametrize("raw,expected", [
    (92500, "09:25:00"),
    (92500.0, "09:25:00"),
    (143000, "14:30:00"),
    (53000, "05:30:00"),       # 补零到 6 位
    ("", ""),
    (None, ""),
    ("abc", "abc"),            # 非数字原样截断
    ("123456789", "12345678"),  # 超长截断
])
def test_ladder_seal_time(raw, expected):
    assert svc._ladder_seal_time(raw) == expected


def test_ladder_score_baseline_and_levels():
    """早盘强封 + 厚封单应给高分；尾盘 + 炸板不回封应给低分。"""
    strong = svc._ladder_score(
        {"连板数": 2, "首次封板时间": 92500, "封板资金": 1e8, "流通市值": 1e9,
         "炸板次数": 0, "所属行业": "半导体", "涨停统计": "2/2"},
        {"半导体": 3},
    )
    weak = svc._ladder_score(
        {"连板数": 2, "首次封板时间": 143000, "封板资金": 1e7, "流通市值": 1e9,
         "炸板次数": 3, "换手率": 25.0, "所属行业": "半导体"},
        {"半导体": 3},
    )
    assert strong["level"] == "高"
    assert strong["resealed"] is False
    assert strong["sector_zt_count"] == 3
    assert weak["level"] == "低"
    assert 0.0 <= weak["score"] <= 100.0


def test_ladder_score_clamps_to_0_100():
    rec = {"连板数": 1, "首次封板时间": "09:20:00", "封板资金": 1e9, "流通市值": 1e8,
           "炸板次数": 0, "换手率": 10.0, "涨停统计": "5/5"}
    out = svc._ladder_score(rec, {"X": 10})
    assert 0.0 <= out["score"] <= 100.0
    # 56 基准 +12 早盘强封 +12 厚封单 +4 无炸板 +3 换手 +3 涨停统计 = 90
    assert out["score"] == 90.0


def test_ladder_hist_prior_fine_and_coarse():
    calib = {
        "by_height": {"2": {"n": 100, "rate_pct": 30.0}},
        "by_height_turnover": {"2|<2": {"n": 40, "rate_pct": 58.4}},
    }
    fine = svc._ladder_hist_prior(2, 1.5, calib, min_samples=30)
    assert fine is not None and fine["rate_pct"] == 58.4
    coarse = svc._ladder_hist_prior(2, 10.0, calib, min_samples=30)
    assert coarse is not None and coarse["rate_pct"] == 30.0
    assert svc._ladder_hist_prior(9, None, calib, min_samples=30) is None


def test_ladder_factor_multiplier_fitted_vs_heuristic():
    # seal_strength_pct=15.0 落在 ge10 桶；拟合倍率样本达标即接管经验值
    fit = {"factors": {"封单强度": {"ge10": {"applied": True, "multiplier": 1.9}}}}
    mul, src = svc._ladder_factor_multiplier("封单强度", {"seal_strength_pct": 15.0}, 1.35, fit)
    assert (mul, src) == (1.9, "fitted")
    mul, src = svc._ladder_factor_multiplier("炸板", {"broken_count": 0}, 0.55, fit)
    assert (mul, src) == (0.55, "heuristic")


def test_ladder_limit_up_prob_missing_calibration_and_no_pool():
    """标定表缺失且当日无晋级率样本时给出明确降级原因，不抛异常。"""
    ctx = svc._LadderProbContext(
        base_rate={}, calib={}, calib_min_samples=30,
        pool_total=0, pool_frac=0.0, factor_fit={},
    )
    out = svc._ladder_limit_up_prob({"board_count": 2}, ctx)
    assert out["prob"] is None
    assert out["base_prob"] is None
    assert out["prior"] is None
    assert "标定表缺失" in out["reasons"][0]


def test_ladder_limit_up_prob_pool_fallback():
    """标定表缺失但当日有晋级率样本时降级到全池晋级率。"""
    ctx = svc._LadderProbContext(
        base_rate={1: {"from_board": 1, "total": 10, "promoted": 3, "rate_pct": 30.0}},
        calib={}, calib_min_samples=30,
        pool_total=10, pool_frac=0.3, factor_fit={},
    )
    out = svc._ladder_limit_up_prob({"board_count": 2}, ctx)
    assert out["base_prob"] == 30.0
    assert out["prior"] == "pool_fallback"
    assert out["prob"] is not None and 0 < out["prob"] < 100
