# -*- coding: utf-8 -*-
"""次日「收涨概率」口径链路回归：低层计算 → 汇总字段 → 台账落库。

背景（2026-10-15 概率口径审计）
    引擎/确定性档（线上绝大多数行）不传采样样本，旧实现把 prob_up 硬编码为 50%
    再经小样本平滑，输出**恒为 50%**——「上涨概率与实际上涨零相关」的根因。
    本文件锁定修复后的三层一致性：
      1) 低层：无采样样本时 p = Φ(预测涨跌幅 / 单日 σ)，σ 与置信区间同源；
      2) 汇总：next_day_prob_up / next_day_prob_up_source / next_day_prob_sigma_pct 三者自洽；
      3) 台账：prob_up / prob_source / prob_sigma_pct 落库并在旧库上自动补列。
"""

from __future__ import annotations

import math
import sqlite3
import time
from datetime import date

import numpy as np
import pandas as pd
import pytest

from src.services.kronos.service import (
    _build_confidence_bands_raw,
    _build_next_day_forecast,
    _normal_cdf,
    _prob_up_series,
    _theoretical_sigma_rel,
)


def _pred(close: float) -> pd.DataFrame:
    """单根预测 bar（其余 OHLC 由 close 派生，保证物理一致）。"""
    return pd.DataFrame([{
        "open": close, "high": close * 1.01, "low": close * 0.99, "close": close,
        "volume": 1_000_000.0,
    }], index=pd.to_datetime(["2026-10-16"]))


def _summary(close: float, **kwargs) -> dict:
    return _build_next_day_forecast(
        last_close=100.0,
        pred_df=_pred(close),
        samples_close=None,
        ewma_vol=kwargs.pop("ewma_vol", 0.02),
        dispersion_pct=kwargs.pop("dispersion_pct", 0.0),
        consensus_score=50.0,
        data_quality_score=100.0,
        regime_risk_level="normal",
        **kwargs,
    )


# ── 低层：σ 与正态 CDF ────────────────────────────────────────────────────


def test_theoretical_sigma_matches_band_formula():
    """σ 必须与置信区间理论分支同源：sqrt((ewma·√t)² + 离散度²)。"""
    sigma = _theoretical_sigma_rel(0.02, 0.01, days_ahead=1)
    assert sigma == pytest.approx(math.sqrt(0.02 ** 2 + 0.01 ** 2), rel=1e-9)

    upper, lower, upper95, lower95 = _build_confidence_bands_raw(
        point_close=100.0, days_ahead=1, ewma_vol=0.02, sample_std_pct=0.01)
    # 区间端点落库时四舍五入到 4 位小数，故容差放到 1e-4。
    assert (upper - 100.0) / 100.0 == pytest.approx(sigma * 1.5, abs=1e-4)
    assert (upper95 - 100.0) / 100.0 == pytest.approx(sigma * 1.96, abs=1e-4)
    assert (100.0 - lower) == pytest.approx(upper - 100.0, abs=1e-4)
    assert lower95 < lower


def test_normal_cdf_bounds():
    assert _normal_cdf(0.0) == pytest.approx(0.5, abs=1e-12)
    assert _normal_cdf(1.96) == pytest.approx(0.975, abs=5e-4)
    assert _normal_cdf(-1.96) == pytest.approx(0.025, abs=5e-4)


# ── 汇总：概率不再是常数，且与 σ 同源 ─────────────────────────────────────


def test_prob_up_is_not_a_constant_without_samples():
    """核心回归：无采样样本时，概率必须随预测涨跌幅变化（旧实现恒 50%）。"""
    flat = _summary(100.0)          # 预测收平
    up = _summary(103.0)            # 预测涨 3%
    down = _summary(97.0)           # 预测跌 3%

    probs = [flat["next_day_prob_up"], up["next_day_prob_up"], down["next_day_prob_up"]]
    assert flat["next_day_prob_up"] == pytest.approx(50.0, abs=0.1)
    assert up["next_day_prob_up"] > 50.0
    assert down["next_day_prob_up"] < 50.0
    assert len({round(p, 1) for p in probs}) == 3, probs


def test_prob_up_matches_normal_formula_and_sigma_is_recorded():
    """σ 必须等于「下一交易日区间」用的那份（= ewma_vol，不含离散度），**并按台账校准倍数放大**。

    2026-10-16 台账实测（n=30，`|dev_close_pct| / prob_sigma_pct`）：p50 = 1.84 → 理论 σ 只有实际
    误差一半左右，直接用会系统性过度自信，故概率与台账记录的 σ 同步乘 `_PROB_SIGMA_SCALE`（默认 1.8）。
    """
    from src.services.kronos.service import _PROB_SIGMA_SCALE

    summary = _summary(103.0, ewma_vol=0.02, dispersion_pct=1.5)

    sigma_rel = 0.02 * _PROB_SIGMA_SCALE
    expected = _normal_cdf((summary["next_day_close"] - 100.0) / 100.0 / sigma_rel) * 100.0
    assert summary["next_day_prob_sigma_pct"] == pytest.approx(sigma_rel * 100.0, abs=5e-4)
    assert summary["next_day_prob_up"] == pytest.approx(
        min(95.0, max(5.0, expected)), abs=0.15)
    assert summary["next_day_prob_up_source"] == "model-band"


def test_prob_sigma_scale_one_rolls_back_to_legacy_caliber(monkeypatch):
    """回滚守门：`KRONOS_PROB_SIGMA_SCALE=1.0` 时概率与台账 σ 逐位回到旧口径（2.0%）。"""
    import src.services.kronos.service as svc

    monkeypatch.setattr(svc, "_PROB_SIGMA_SCALE", 1.0)
    summary = _summary(103.0, ewma_vol=0.02, dispersion_pct=1.5)

    assert summary["next_day_prob_sigma_pct"] == pytest.approx(2.0, abs=5e-4)
    expected = _normal_cdf((summary["next_day_close"] - 100.0) / 100.0 / 0.02) * 100.0
    assert summary["next_day_prob_up"] == pytest.approx(
        min(95.0, max(5.0, expected)), abs=0.15)


def test_prob_up_source_marks_sample_frequency_when_samples_exist():
    samples = np.array([[101.0], [102.0], [99.0], [103.0], [98.0]])
    summary = _build_next_day_forecast(
        last_close=100.0, pred_df=_pred(101.0), samples_close=samples,
        ewma_vol=0.02, dispersion_pct=0.0, consensus_score=50.0,
        data_quality_score=100.0, regime_risk_level="normal")

    assert summary["next_day_prob_up_source"] == "sample-frequency"
    # 5 个样本里 3 个高于昨收 → 平滑后落在 50%~80% 之间
    assert 50.0 < summary["next_day_prob_up"] < 80.0


def test_prob_up_stays_within_floor_and_cap():
    """极端预测也不给出 0/100% 的绝对概率。"""
    assert _summary(160.0)["next_day_prob_up"] <= 95.0
    assert _summary(40.0)["next_day_prob_up"] >= 5.0


# ── 逐根概率：与汇总同一口径 ──────────────────────────────────────────────


def test_prob_up_series_uses_same_normal_formula():
    closes = np.array([101.0, 102.0, 101.5])
    series = _prob_up_series(None, closes, 100.0, up_ratio=50.0, sigma_rel=0.02)

    assert series[0] == pytest.approx(_normal_cdf(0.01 / 0.02), abs=1e-4)
    assert series[1] == pytest.approx(_normal_cdf((102.0 - 101.0) / 101.0 / 0.02), abs=1e-4)
    assert series[2] == pytest.approx(_normal_cdf((101.5 - 102.0) / 102.0 / 0.02), abs=1e-4)
    assert series[0] > 0.5 > series[2]


def test_prob_up_series_keeps_legacy_fallback_without_sigma():
    """未传 σ（旧调用方）时退化为历史口径，保持向后兼容。"""
    series = _prob_up_series(None, np.array([101.0]), 100.0, up_ratio=60.0)
    assert series[0] == pytest.approx(0.5 * 0.60 + 0.5 * 0.62, abs=1e-4)


# ── 样本分位极值（口径对照用）────────────────────────────────────────────


def test_sample_band_extremes_are_recorded_but_do_not_change_display():
    """采样路径的极值分位只留痕：必须比「平均路径极值」更宽，且不改展示价。"""
    last_close = 100.0
    # 5 条采样路径的首根 bar：高/低分散（平均后会被平滑掉）
    highs = np.array([[103.0], [104.5], [101.5], [106.0], [102.0]])
    lows = np.array([[97.0], [95.5], [98.5], [94.0], [96.5]])
    pred = _pred(100.5)   # 平均路径（极值很窄）

    base = _build_next_day_forecast(
        last_close=last_close, pred_df=pred, samples_close=None,
        ewma_vol=0.02, dispersion_pct=1.0, consensus_score=50.0,
        data_quality_score=100.0, regime_risk_level="normal")
    with_samples = _build_next_day_forecast(
        last_close=last_close, pred_df=pred, samples_close=None,
        samples_high=highs, samples_low=lows,
        ewma_vol=0.02, dispersion_pct=1.0, consensus_score=50.0,
        data_quality_score=100.0, regime_risk_level="normal")

    # 展示价不受影响（口径对照是并列留痕，不是切换）
    for key in ("next_day_high", "next_day_low", "next_day_close"):
        assert with_samples[key] == pytest.approx(base[key])
    assert base["next_day_sample_high"] is None
    # 样本分位极值：高取 84 分位、低取 16 分位，必然比平均路径宽
    assert with_samples["next_day_sample_band_n"] == 5
    assert with_samples["next_day_sample_high"] > base["next_day_high"]
    assert with_samples["next_day_sample_low"] < base["next_day_low"]


def test_sample_band_needs_at_least_three_paths():
    """样本 <3 条时不给分位结论（避免用极值冒充分位）。"""
    summary = _build_next_day_forecast(
        last_close=100.0, pred_df=_pred(100.5), samples_close=None,
        samples_high=np.array([[103.0], [104.0]]), samples_low=np.array([[97.0], [96.0]]),
        ewma_vol=0.02, dispersion_pct=1.0, consensus_score=50.0,
        data_quality_score=100.0, regime_risk_level="normal")
    assert summary["next_day_sample_high"] is None
    assert summary["next_day_sample_low"] is None


# ── 台账：概率与口径落库 ─────────────────────────────────────────────────


def test_ledger_persists_probability_fields(tmp_path, monkeypatch):
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("KRONOS_NEXT_DAY_VERIFY_ON_RECORD", "0")

    from src.services.kronos import next_day_ledger as ndl

    # 固定台账保留窗口基准日，避免 2026-10 夹具随真实日期滑出 30 天窗口后写入即被裁剪
    monkeypatch.setattr(ndl, "_today", lambda: date(2026, 10, 16))

    summary = _summary(103.0, ewma_vol=0.02, dispersion_pct=0.01)
    summary.update({
        "last_close": 100.0,
        "next_day_regime": {},
        "path_calibration_factor": 1.0,
    })
    ndl.record_forecast(
        stock_code="600519",
        stock_name="贵州茅台",
        as_of_date="2026-10-15",
        target_date="2026-10-16",
        market="cn",
        summary=summary,
        engine_tier="engine",
        # 固定写入时刻：台账有时间倒挂护栏（目标日不得早于写入日），
        # 不注入 now 会让用例随运行日期漂移而在目标日过后必失败。
        now="2026-10-16",
    )

    conn = sqlite3.connect(str(tmp_path / "ledger.db"))
    conn.row_factory = sqlite3.Row
    row = dict(conn.execute("SELECT * FROM next_day_forecasts").fetchone())
    conn.close()

    assert row["prob_up"] == pytest.approx(summary["next_day_prob_up"], abs=0.01)
    assert row["prob_source"] == "model-band"
    assert row["prob_sigma_pct"] == pytest.approx(summary["next_day_prob_sigma_pct"], rel=1e-6)


def test_ledger_migrates_old_db_without_probability_columns(tmp_path, monkeypatch):
    """老库升级：CREATE TABLE IF NOT EXISTS 不会补列，连接时必须自动 ALTER。"""
    db = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db))
    conn.execute(
        "CREATE TABLE next_day_forecasts (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "stock_code TEXT NOT NULL, as_of_date TEXT NOT NULL, target_date TEXT NOT NULL, "
        "created_at TEXT NOT NULL)")
    conn.commit()
    conn.close()

    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(db))
    from src.services.kronos import next_day_ledger as ndl

    conn = ndl._connect()
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(next_day_forecasts)")}
    finally:
        conn.close()

    assert {"prob_up", "prob_source", "prob_sigma_pct", "prob_market_prior",
            "sample_high", "sample_low", "sample_band_n"} <= cols


# ── 市场条件概率（第二层）──────────────────────────────────────────────────


def test_combine_with_market_prior_is_backward_compatible():
    """先验缺失 / 先验=50% 时必须与旧口径完全一致（可回滚）。"""
    from src.services.quant.prob_calibration import combine_with_market_prior

    assert combine_with_market_prior(0.70, None) == pytest.approx(0.70, abs=1e-9)
    assert combine_with_market_prior(0.70, 0.50) == pytest.approx(0.70, abs=1e-9)
    assert combine_with_market_prior(0.30, 0.50) == pytest.approx(0.30, abs=1e-9)


def test_combine_with_market_prior_moves_toward_the_prior():
    """先验偏空把概率往下拉、偏多往上抬，且保持单调与边界内。"""
    from src.services.quant.prob_calibration import combine_with_market_prior

    bear = combine_with_market_prior(0.70, 0.25)
    bull = combine_with_market_prior(0.70, 0.75)
    assert bear < 0.70 < bull
    assert 0.01 <= bear <= 0.99 and 0.01 <= bull <= 0.99
    # 先验越极端，结果越极端
    assert combine_with_market_prior(0.70, 0.10) < combine_with_market_prior(0.70, 0.40)


def test_market_prior_never_blocks_and_is_fail_open(monkeypatch):
    """先验取数只读缓存：首次调用立即返回 None 并由后台预热，不阻塞预测热路径。"""
    from src.services.quant import prob_calibration as pc

    monkeypatch.setattr(pc, "_prior_cache", {"at": 0.0, "key": "", "value": None, "warm": 0.0})
    monkeypatch.setattr(pc, "_prior_thread", None)
    monkeypatch.setattr(pc, "_fetch_market_prior", lambda: {"prob_up": 0.62})

    assert pc.market_prior_up() is None          # 首次不阻塞
    for _ in range(50):                          # 等后台线程写入缓存
        if pc.market_prior_up() is not None:
            break
        time.sleep(0.02)
    assert pc.market_prior_up()["prob_up"] == pytest.approx(0.62)


def test_market_prior_fetch_failure_stays_fail_open(monkeypatch):
    from src.services.quant import prob_calibration as pc

    def _boom():
        raise RuntimeError("market service down")

    monkeypatch.setattr(pc, "_fetch_market_prior", _boom)
    monkeypatch.setattr(pc, "_prior_cache", {"at": 0.0, "key": "", "value": None, "warm": 0.0})
    monkeypatch.setattr(pc, "_prior_thread", None)

    assert pc.market_prior_up() is None
