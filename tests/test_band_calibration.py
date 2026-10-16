# -*- coding: utf-8 -*-
"""个股区间宽度校正表（band_calibration）与区间缩放的单元测试。

覆盖三类风险：
1. fail-open —— 文件缺失 / JSON 损坏 / 标定过期，都必须退化为中性值 1.0，
   否则一旦线上标定文件异常，预测区间会被错误缩放。
2. 只放宽不收窄 —— 标定文件被人为写小（k < 1）时必须被钳制，因为留出验证
   证明收窄会带来欠覆盖（对称模式曾导致 33/80 只恶化）。
3. 区间关系不变式 —— 缩放后仍须满足 95% 界 ⊇ 86% 界 ⊇ 点估计 ⊇ 下界。
"""
from __future__ import annotations

import json
import time

import pytest

from src.services.kronos import band_calibration as bc
from src.services.kronos.service import _build_confidence_bands, _scale_band_width


@pytest.fixture(autouse=True)
def _clear_cache():
    """校正表是模块级缓存，测试之间必须隔离。"""
    bc._cache.clear()
    yield
    bc._cache.clear()


def _write(tmp_path, stocks, days_ago: float = 0.0) -> str:
    ts = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - days_ago * 86400))
    path = tmp_path / "kronos_band_calibration.json"
    path.write_text(
        json.dumps({"meta": {"version": 1, "generated_at": ts}, "stocks": stocks}, ensure_ascii=False),
        encoding="utf-8",
    )
    return str(path)


# ── fail-open 行为 ──────────────────────────────────────────────────────

def test_missing_file_returns_neutral(monkeypatch, tmp_path):
    monkeypatch.setenv("KRONOS_BAND_CALIBRATION_FILE", str(tmp_path / "not-exist.json"))
    assert bc.get_multiplier("000980") == 1.0
    assert bc.describe()["entries"] == 0


def test_corrupted_json_returns_neutral(monkeypatch, tmp_path):
    path = tmp_path / "broken.json"
    path.write_text("{ this is not json", encoding="utf-8")
    monkeypatch.setenv("KRONOS_BAND_CALIBRATION_FILE", str(path))
    assert bc.get_multiplier("000980") == 1.0


def test_stale_file_is_ignored(monkeypatch, tmp_path):
    """超过 STALE_DAYS 未更新 → 整体失效（防止长期未重标定却持续生效）。"""
    path = _write(tmp_path, {"000980": {"k": 1.6, "n": 45}}, days_ago=bc.STALE_DAYS + 5)
    monkeypatch.setenv("KRONOS_BAND_CALIBRATION_FILE", path)
    assert bc.get_multiplier("000980") == 1.0


def test_fresh_file_is_used(monkeypatch, tmp_path):
    path = _write(tmp_path, {"000980": {"k": 1.6, "n": 45}}, days_ago=1)
    monkeypatch.setenv("KRONOS_BAND_CALIBRATION_FILE", path)
    assert bc.get_multiplier("000980") == pytest.approx(1.6)


# ── 取值与钳制 ──────────────────────────────────────────────────────────

def test_unknown_code_returns_neutral(monkeypatch, tmp_path):
    path = _write(tmp_path, {"000980": {"k": 1.6}})
    monkeypatch.setenv("KRONOS_BAND_CALIBRATION_FILE", path)
    assert bc.get_multiplier("600519") == 1.0
    assert bc.get_multiplier("") == 1.0


def test_suffix_code_is_matched(monkeypatch, tmp_path):
    path = _write(tmp_path, {"000980": {"k": 1.6}})
    monkeypatch.setenv("KRONOS_BAND_CALIBRATION_FILE", path)
    assert bc.get_multiplier("000980.SZ") == pytest.approx(1.6)
    assert bc.get_multiplier("000980.sz") == pytest.approx(1.6)


def test_narrowing_is_clamped_to_neutral(monkeypatch, tmp_path):
    """只放宽不收窄：文件里写 k<1 时必须被抬到 1.0。"""
    path = _write(tmp_path, {"000980": {"k": 0.7}})
    monkeypatch.setenv("KRONOS_BAND_CALIBRATION_FILE", path)
    assert bc.get_multiplier("000980") == 1.0


def test_upper_bound_is_clamped(monkeypatch, tmp_path):
    path = _write(tmp_path, {"000980": {"k": 99.0}})
    monkeypatch.setenv("KRONOS_BAND_CALIBRATION_FILE", path)
    assert bc.get_multiplier("000980") == pytest.approx(bc.MAX_MULTIPLIER)


def test_flat_float_format_supported(monkeypatch, tmp_path):
    """兼容 stocks 直接给标量的旧格式。"""
    path = _write(tmp_path, {"000980": 1.4})
    monkeypatch.setenv("KRONOS_BAND_CALIBRATION_FILE", path)
    assert bc.get_multiplier("000980") == pytest.approx(1.4)


def test_invalid_entries_are_skipped(monkeypatch, tmp_path):
    path = _write(tmp_path, {"000980": {"k": "bad"}, "600519": {"k": -1}, "000001": {"k": 1.2}})
    monkeypatch.setenv("KRONOS_BAND_CALIBRATION_FILE", path)
    assert bc.get_multiplier("000980") == 1.0
    assert bc.get_multiplier("600519") == 1.0
    assert bc.get_multiplier("000001") == pytest.approx(1.2)


def test_cache_invalidated_on_file_change(monkeypatch, tmp_path):
    """按 mtime 感知：文件内容变化后应重新解析。"""
    path = _write(tmp_path, {"000980": {"k": 1.2}})
    monkeypatch.setenv("KRONOS_BAND_CALIBRATION_FILE", path)
    assert bc.get_multiplier("000980") == pytest.approx(1.2)

    time.sleep(0.01)
    with open(path, "w", encoding="utf-8") as fh:
        ts = time.strftime("%Y-%m-%dT%H:%M:%S")
        json.dump({"meta": {"generated_at": ts}, "stocks": {"000980": {"k": 1.8}}}, fh)
    assert bc.get_multiplier("000980") == pytest.approx(1.8)


# ── 区间缩放不变式 ──────────────────────────────────────────────────────

def test_scale_is_noop_at_neutral():
    args = (2.29, 2.40, 2.15, 2.45, 2.10)
    assert _scale_band_width(*args, 1.0) == (2.40, 2.15, 2.45, 2.10)
    # 非法值同样退化为不缩放
    assert _scale_band_width(*args, None) == (2.40, 2.15, 2.45, 2.10)
    assert _scale_band_width(*args, float("nan")) == (2.40, 2.15, 2.45, 2.10)


def test_scale_widens_both_sides_proportionally():
    point = 2.29
    upper, lower, upper95, lower95 = _scale_band_width(point, 2.40, 2.15, 2.45, 2.10, 2.0)
    assert upper == pytest.approx(point + (2.40 - point) * 2.0)
    assert lower == pytest.approx(point - (point - 2.15) * 2.0)
    assert upper95 >= upper
    assert lower95 <= lower


def test_scale_never_narrows():
    """传入 k<1 时应按 1.0 处理（只放宽不收窄）。"""
    args = (2.29, 2.40, 2.15, 2.45, 2.10)
    assert _scale_band_width(*args, 0.5) == (2.40, 2.15, 2.45, 2.10)


def test_scale_respects_upper_clamp():
    point = 2.29
    _u, _l, upper95, _l95 = _scale_band_width(point, 2.40, 2.15, 2.45, 2.10, 999.0)
    # 上限被钳制到 _MAX_BAND_MULTIPLIER（2026-10-16 台账实测后由 3.0 放宽到 4.0：
    # 包住 80% 需要 2.5~6.5×，原 3.0 恰好卡住最需要加宽的那一档）
    from src.services.kronos.service import _MAX_BAND_MULTIPLIER

    assert _MAX_BAND_MULTIPLIER == pytest.approx(4.0)
    assert upper95 == pytest.approx(point + (2.45 - point) * _MAX_BAND_MULTIPLIER)


def test_confidence_bands_default_matches_raw():
    """width_multiplier 缺省时，包装函数与原始实现输出一致。"""
    from src.services.kronos.service import _build_confidence_bands_raw

    for kwargs in (
        dict(point_close=2.29, days_ahead=1, ewma_vol=0.032),
        dict(point_close=2.29, days_ahead=3, ewma_vol=0.032, sample_std_pct=0.01),
    ):
        assert _build_confidence_bands(**kwargs) == _build_confidence_bands_raw(**kwargs)


def test_confidence_bands_multiplier_widens():
    """给定倍数后区间应更宽，且仍包含点估计。"""
    point = 2.29
    base = _build_confidence_bands(point_close=point, days_ahead=1, ewma_vol=0.032)
    wide = _build_confidence_bands(point_close=point, days_ahead=1, ewma_vol=0.032,
                                   width_multiplier=1.5)
    assert wide[0] >= base[0]          # 上界更宽
    assert wide[1] <= base[1]          # 下界更低
    assert wide[1] <= point <= wide[0]  # 仍包含点估计
