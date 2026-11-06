# -*- coding: utf-8 -*-
"""L3 区间 / L4 概率与相对强弱的口径测试。"""

from __future__ import annotations

import json

import pytest

from src.services.kronos import range_probability as rp
from src.services.quant import relative_strength as rs


@pytest.fixture(autouse=True)
def _clear_calibration_cache():
    rp.clear_cache()
    yield
    rp.clear_cache()


def _write_calibration(tmp_path, payload):
    path = tmp_path / "calibration.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_canonical_range_default_is_symmetric_and_contains_anchor(monkeypatch):
    monkeypatch.delenv("KRONOS_NEXT_DAY_CALIBRATION_FILE", raising=False)
    monkeypatch.delenv("KRONOS_NEXT_DAY_RANGE_LEVEL", raising=False)
    monkeypatch.delenv("KRONOS_NEXT_DAY_RANGE_SIGMA_SCALE", raising=False)
    low, high, level, source = rp.canonical_close_range(10.0, 0.03)
    assert low < 10.0 < high
    assert level == pytest.approx(0.80)
    assert source.startswith("sigma-quantile:")
    # 默认 1.8 倍 σ、80% 分位：半宽 = 1.2816 × 0.03 × 1.8 ≈ 6.92%
    assert (high - 10.0) / 10.0 == pytest.approx(0.0692, rel=0.02)


def test_canonical_range_uses_fitted_sigma_scale(tmp_path, monkeypatch):
    path = _write_calibration(tmp_path, {
        "enabled": True,
        "version": "test-v1",
        "sample_n": 100,
        "range": {"level": 0.8, "sigma_scale": 1.0},
    })
    monkeypatch.setenv("KRONOS_NEXT_DAY_CALIBRATION_FILE", str(path))
    rp.clear_cache()
    low, high, _, source = rp.canonical_close_range(10.0, 0.03)
    assert source == "sigma-quantile:test-v1"
    # σ 系数 1.0 → 半宽 = 1.2816 × 3% ≈ 3.84%
    assert (high - 10.0) / 10.0 == pytest.approx(0.0384, rel=0.02)


def test_probability_identity_without_calibration(monkeypatch):
    monkeypatch.delenv("KRONOS_NEXT_DAY_CALIBRATION_FILE", raising=False)
    value, source = rp.calibrate_next_day_prob(62.5)
    assert value == pytest.approx(62.5)
    assert source == "identity"


def test_probability_isotonic_mapping_is_applied(tmp_path, monkeypatch):
    path = _write_calibration(tmp_path, {
        "enabled": True,
        "version": "test-v2",
        "sample_n": 200,
        "prob": {
            "method": "isotonic",
            "map": [[0.0, 0.10], [0.5, 0.50], [1.0, 0.90]],
        },
    })
    monkeypatch.setenv("KRONOS_NEXT_DAY_CALIBRATION_FILE", str(path))
    rp.clear_cache()
    assert rp.calibrate_next_day_prob(10.0)[0] == pytest.approx(18.0, abs=0.01)
    assert rp.calibrate_next_day_prob(60.0)[0] == pytest.approx(58.0, abs=0.01)
    assert rp.calibrate_next_day_prob(95.0)[0] == pytest.approx(86.0, abs=0.01)
    assert rp.calibrate_next_day_prob(60.0)[1] == "isotonic:test-v2"
    # 单调性：校准不能推翻原始排序
    assert rp.calibrate_next_day_prob(10.0)[0] < rp.calibrate_next_day_prob(60.0)[0]


def test_probability_ignores_under_sampled_table(tmp_path, monkeypatch):
    path = _write_calibration(tmp_path, {
        "enabled": True,
        "version": "tiny",
        "sample_n": 3,
        "prob": {"method": "isotonic", "map": [[0.0, 0.0], [1.0, 1.0]]},
    })
    monkeypatch.setenv("KRONOS_NEXT_DAY_CALIBRATION_FILE", str(path))
    rp.clear_cache()
    value, source = rp.calibrate_next_day_prob(70.0)
    assert value == pytest.approx(70.0)
    assert source == "identity"


def test_relative_strength_rank_and_percentile_are_monotone():
    items = {
        f"{i:06d}": {"close": 100.0 + i, "prev_close": 100.0}
        for i in range(40)
    }
    meta = rs.attach_relative_strength(items)
    assert meta["applied"] is True
    assert meta["n"] == 40
    # 收益最高者为第 1 名，最低者为第 40 名
    assert items["000039"]["rel_strength_rank"] == 1
    assert items["000000"]["rel_strength_rank"] == 40
    assert items["000039"]["rel_strength_band"] == "强势领涨"
    assert items["000000"]["rel_strength_band"] == "弱势领跌"
    # 分位随排名严格递减（并列除外）
    ordered = sorted(items.values(), key=lambda row: row["rel_strength_rank"])
    pcts = [row["rel_strength_pct"] for row in ordered]
    assert pcts == sorted(pcts, reverse=True)


def test_relative_strength_skips_small_batches():
    items = {f"{i:06d}": {"close": 100.0 + i, "prev_close": 100.0} for i in range(10)}
    meta = rs.attach_relative_strength(items)
    assert meta["applied"] is False
    assert all("rel_strength_pct" not in row for row in items.values())


def test_relative_strength_ignores_missing_prices():
    items = {
        **{f"{i:06d}": {"close": 100.0 + i, "prev_close": 100.0} for i in range(19)},
        "bad": {"close": None, "prev_close": 0},
    }
    meta = rs.attach_relative_strength(items)
    # 19 只有效样本 < 20：不计算，缺失行也不会被伪造成 0 分位
    assert meta["n"] == 19
    assert meta["applied"] is False
    assert "rel_strength_pct" not in items["bad"]
