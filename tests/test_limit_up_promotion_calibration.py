# -*- coding: utf-8 -*-
"""连板晋级率：历史标定表读取 + 基准收缩（打板概率的先验）。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from src.services import short_term_review_service as svc


def test_resolve_promotion_base_shrinks_towards_historical_prior():
    # 昨日 2 板仅 3 只、今日 0 只晋级：没有先验时被压到 10%，有历史先验(32.5%)时回升
    stat = {"from_board": 2, "total": 3, "promoted": 0, "rate_pct": 0.0}
    pool_only = svc.resolve_promotion_base(
        board_count=2, today_stat=stat, borrowed=False, hist_prior=None, pool_frac=0.20,
    )
    assert pool_only is not None and pool_only["prior"] == "pool"
    assert abs(pool_only["base_frac"] - 0.10) < 1e-9

    with_hist = svc.resolve_promotion_base(
        board_count=2, today_stat=stat, borrowed=False,
        hist_prior={"n": 3348, "rate_pct": 32.5, "frac": 0.325}, pool_frac=0.20,
    )
    assert with_hist is not None and with_hist["prior"] == "historical"
    assert abs(with_hist["base_frac"] - (0 + 3 * 0.325) / (3 + 3)) < 1e-9
    assert with_hist["base_frac"] > pool_only["base_frac"]
    assert "32.5%" in with_hist["prior_label"]


def test_resolve_promotion_base_uses_history_when_today_has_no_sample():
    resolved = svc.resolve_promotion_base(
        board_count=6, today_stat=None, borrowed=True,
        hist_prior={"n": 200, "rate_pct": 55.9, "frac": 0.559}, pool_frac=0.20,
    )
    assert resolved is not None
    assert abs(resolved["base_frac"] - 0.559) < 1e-9
    assert "6" in resolved["observed"]


def test_resolve_promotion_base_returns_none_without_any_sample():
    assert svc.resolve_promotion_base(
        board_count=9, today_stat=None, borrowed=True, hist_prior=None, pool_frac=0.20,
    ) is None


def test_hist_hint_distinguishes_thin_height_from_missing_table():
    resolved = svc.resolve_promotion_base(
        board_count=9,
        today_stat={"from_board": 9, "total": 2, "promoted": 1, "rate_pct": 50.0},
        borrowed=False, hist_prior=None, pool_frac=0.28,
        hist_hint="历史该高度样本不足（17<30）",
    )
    assert resolved is not None
    assert "历史该高度样本不足" in resolved["prior_label"]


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
