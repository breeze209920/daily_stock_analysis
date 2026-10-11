# -*- coding: utf-8 -*-
"""连板晋级率：历史标定表读取 + 基准收缩（打板概率的先验）。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from src.services import short_term_review_service as svc


def test_select_hist_prior_prefers_fine_then_height():
    """基准只用历史标定：细档（高度×换手）→ 只按高度。"""
    calib = {
        "by_height": {"2": {"n": 2231, "rate_pct": 30.2}},
        "by_height_turnover": {"2|<2": {"n": 329, "rate_pct": 58.4}},
    }
    fine = svc.select_hist_prior(2, 1.5, calib, min_samples=30)
    assert fine is not None and fine["tier"] == "height_turnover"
    assert abs(fine["frac"] - 0.584) < 1e-9

    coarse = svc.select_hist_prior(2, 12.0, calib, min_samples=30)
    assert coarse is not None and coarse["tier"] == "height"
    assert abs(coarse["frac"] - 0.302) < 1e-9


def test_select_hist_prior_falls_back_to_overall_rate():
    """细档与高度都没有样本时，退到标定表的全体晋级率，而不是当日那个 2~8 只的小样本。"""
    calib = {
        "by_height": {}, "by_height_turnover": {}, "by_turnover": {},
        "events": 18893, "overall_rate_pct": 18.5,
    }
    prior = svc.select_hist_prior(9, 4.0, calib, min_samples=30)
    assert prior is not None and prior["tier"] == "overall"
    assert abs(prior["frac"] - 0.185) < 1e-9
    assert "全体" in prior["label"]

    # 标定表整体不可用 → 不产出先验（调用方据此不给概率）
    assert svc.select_hist_prior(9, 4.0, {}, min_samples=30) is None
    assert svc.select_hist_prior(9, 4.0, None, min_samples=30) is None


def test_select_hist_prior_uses_turnover_tier_for_thin_heights():
    """该高度历史样本不足时，先退「只按换手」，而不是一刀切全体晋级率。"""
    calib = {
        "by_height": {},                      # 9 板没有足够样本
        "by_height_turnover": {},
        "by_turnover": {"2~5": {"n": 4513, "rate_pct": 13.8}},
        "events": 18893, "overall_rate_pct": 18.5,
    }
    prior = svc.select_hist_prior(9, 4.0, calib, min_samples=30)
    assert prior is not None and prior["tier"] == "turnover"
    assert abs(prior["frac"] - 0.138) < 1e-9
    assert "换手 2~5%" in prior["label"]

    # 连换手档也不足 → 才退全体
    thin = dict(calib, by_turnover={"2~5": {"n": 5, "rate_pct": 40.0}})
    assert svc.select_hist_prior(9, 4.0, thin, min_samples=30)["tier"] == "overall"


def test_load_promotion_calibration_reads_file_and_fails_open(tmp_path, monkeypatch):
    payload = {
        "generated_at": "2026-10-11T18:00:00",
        "by_height": {"1": {"n": 21688, "promoted": 3356, "rate_pct": 15.5}},
    }
    path = tmp_path / "calibration.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("LIMIT_UP_PROMOTION_CALIBRATION_PATH", str(path))
    loaded = svc.load_promotion_calibration()
    assert loaded["by_height"]["1"]["rate_pct"] == 15.5

    # 文件不存在 → 返回空表（fail-open，不抛异常）
    monkeypatch.setenv("LIMIT_UP_PROMOTION_CALIBRATION_PATH", str(tmp_path / "missing.json"))
    assert svc.load_promotion_calibration() == {}


def test_load_factor_fit_reads_fresh_table_and_expires_stale_one(tmp_path, monkeypatch):
    path = tmp_path / "fit.json"
    now = datetime.now()
    payload = {
        "generated_at": now.isoformat(timespec="seconds"),
        "samples": 120,
        "factors": {"封单强度": {"ge20": {"applied": True, "multiplier": 1.8}}},
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("LIMIT_UP_FACTOR_FIT_PATH", str(path))
    svc._FACTOR_FIT_CACHE.update({"mtime": None, "data": {}})
    assert svc.load_factor_fit()["factors"]["封单强度"]["ge20"]["multiplier"] == 1.8

    payload["generated_at"] = (now - timedelta(days=40)).isoformat(timespec="seconds")
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    svc._FACTOR_FIT_CACHE.update({"mtime": None, "data": {}})
    monkeypatch.setenv("LIMIT_UP_FACTOR_FIT_MAX_AGE_DAYS", "21")
    assert svc.load_factor_fit() == {}

    monkeypatch.setenv("LIMIT_UP_FACTOR_FIT_PATH", str(tmp_path / "missing.json"))
    svc._FACTOR_FIT_CACHE.update({"mtime": None, "data": {}})
    assert svc.load_factor_fit() == {}


def test_limit_up_mask_and_scalar_agree_across_boards():
    from src.core.price_limit import is_limit_up_close, limit_up_sealed_mask

    codes = ["600000", "300750", "688048", "920748", "600001", "300750"]
    highs = [10.0, 20.0, 30.0, 40.0, 10.0, 20.0]
    closes = [10.0, 20.0, 30.0, 40.0, 10.0, 20.0]
    # 主板 10% / 双创 20% / 北交所 30% 封板；600001 用 5% 走主板 ST 兜底；最后一条涨幅不足
    pcts = [10.0, 20.0, 20.0, 30.0, 5.0, 10.0]
    expected = [True, True, True, True, True, False]

    mask = limit_up_sealed_mask(codes, highs, closes, pcts)
    assert [bool(x) for x in mask] == expected
    for i, code in enumerate(codes):
        assert is_limit_up_close(code=code, high=highs[i], close=closes[i], pct_chg=pcts[i]) == expected[i]


def test_compose_limit_up_prob_uses_odds_scale_and_never_saturates():
    """倍率是似然比：在几率尺度相乘，不再被 min(90, p) 硬封顶成常数。"""
    strong = svc.compose_limit_up_prob(0.492, [1.6, 1.35, 1.25])
    naive = 49.2 * 1.6 * 1.35 * 1.25
    assert naive > 90.0            # 旧实现会直接撞 90 的天花板
    assert 60.0 < strong < 90.0    # 新实现给出真实数值，不再恰好等于 90
    assert strong < naive

    # 弱票保持低概率（封单弱/尾盘封/炸板多/无板块合力）
    assert svc.compose_limit_up_prob(0.151, [0.8, 0.75, 0.55, 0.9]) < 10.0

    # 倍率为空时回到基准本身；基数越高结果越高（单调）
    assert abs(svc.compose_limit_up_prob(0.30, []) - 30.0) < 1e-6
    assert svc.compose_limit_up_prob(0.40, [1.2]) > svc.compose_limit_up_prob(0.20, [1.2])


def test_turnover_bucket_covers_boundaries_and_missing_values():
    assert svc.turnover_bucket(0.5) == "<2"
    assert svc.turnover_bucket(2.0) == "2~5"
    assert svc.turnover_bucket(4.99) == "2~5"
    assert svc.turnover_bucket(5.0) == "5~10"
    assert svc.turnover_bucket(19.99) == "10~20"
    assert svc.turnover_bucket(20.0) == ">=20"
    assert svc.turnover_bucket(None) is None
    assert svc.turnover_bucket(float("nan")) is None


def test_calibration_script_selects_turnover_column():
    """细档（高度×换手）依赖 SQL 真的把 turnover_rate 选出来——漏选会静默产出空表。"""
    import inspect

    from scripts import calibrate_limit_up_promotion as script

    sql = inspect.getsource(script.build_calibration)
    assert "turnover_rate" in sql


def test_select_hist_prior_prefers_height_x_turnover_and_falls_back():
    calib = {
        "by_height": {"2": {"n": 2231, "rate_pct": 30.2}},
        "by_height_turnover": {
            "2|<2": {"n": 329, "rate_pct": 58.4},
            "2|5~10": {"n": 12, "rate_pct": 20.0},
        },
    }
    fine = svc.select_hist_prior(2, 1.2, calib, min_samples=30)
    assert fine is not None and fine["fine"] is True
    assert abs(fine["frac"] - 0.584) < 1e-9 and "换手 <2%" in fine["label"]

    # 细档样本不足（12 < 30）→ 回退到只按高度
    coarse = svc.select_hist_prior(2, 6.0, calib, min_samples=30)
    assert coarse is not None and coarse["fine"] is False
    assert abs(coarse["frac"] - 0.302) < 1e-9

    # 该股缺换手率 → 同样回退高度
    assert svc.select_hist_prior(2, None, calib, min_samples=30)["fine"] is False

    # 高度与细档都没有足够样本 → 不产出先验
    assert svc.select_hist_prior(9, 1.0, {"by_height": {}, "by_height_turnover": {}}) is None


def test_limit_up_ladder_uses_historical_prior_only(tmp_path, monkeypatch):
    """端到端冒烟：梯队跑完必须给出概率（此前一次改名漏改 tail，这里锁住）。"""
    import pandas as pd

    calib = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "events": 18893,
        "overall_rate_pct": 18.5,
        "by_height": {"2": {"n": 2231, "rate_pct": 30.2}},
        "by_height_turnover": {"2|<2": {"n": 329, "rate_pct": 58.4}},
    }
    path = tmp_path / "calib.json"
    path.write_text(json.dumps(calib, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("LIMIT_UP_PROMOTION_CALIBRATION_PATH", str(path))
    svc._PROMOTION_CALIBRATION_CACHE.update({"mtime": None, "data": {}})

    zt = pd.DataFrame([
        {"代码": "600001", "名称": "甲", "连板数": 2, "最新价": 10.0, "所属行业": "测试",
         "封板资金": 1e8, "流通市值": 1e9, "首次封板时间": 92500, "最后封板时间": 92500,
         "炸板次数": 0, "换手率": 1.5, "涨停统计": "2/2", "涨跌幅": 10.0},
        {"代码": "600002", "名称": "乙", "连板数": 2, "最新价": 10.0, "所属行业": "测试",
         "封板资金": 1e7, "流通市值": 1e9, "首次封板时间": 143000, "最后封板时间": 143000,
         "炸板次数": 3, "换手率": 25.0, "涨停统计": "2/2", "涨跌幅": 10.0},
    ])
    prev = pd.DataFrame([{"代码": "600001", "昨日连板数": 1}])

    ladder = svc.ShortTermReviewService()._calc_limit_up_ladder({"limit_up": zt, "prev_limit_up": prev})
    rows = {r["code"]: r for r in ladder["board_stocks"]}

    # 缩量 2 板取细档 58.4%；放量 25% 无细档 → 回退只按高度 30.2%
    assert rows["600001"]["limit_up_prob_base"] == 58.4
    assert rows["600002"]["limit_up_prob_base"] == 30.2
    assert rows["600001"]["limit_up_prob"] is not None and rows["600001"]["limit_up_prob"] > 0
    head = rows["600001"]["limit_up_prob_reasons"][0]
    assert "换手 <2%" in head and "不参与基准" in head
