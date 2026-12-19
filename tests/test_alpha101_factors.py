# -*- coding: utf-8 -*-
"""Alpha101 纯时序因子与算子测试（移植自 aurumq-rl，MIT）。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.core.factors.alpha101_ops import (
    CLIP_LIMIT,
    delta,
    delay,
    sanitize_factor_series,
    safe_div,
    ts_argmax,
    ts_corr,
    ts_decay_linear,
    ts_rank,
    ts_sum,
    volume_of,
)
from src.nodes.backtest_engine.factor_selection.factor_library import FactorLibrary


@pytest.fixture
def ohlcv_df() -> pd.DataFrame:
    """确定性 OHLCV 面板，index 为字符串交易日（对齐 FactorEngine 契约）。"""
    n = 80
    rng = np.random.default_rng(2026)
    close = 20.0 + np.cumsum(rng.normal(0, 0.4, n))
    close = np.abs(close) + 5.0
    dates = [f"2026{(i // 31) + 1:02d}{(i % 31) + 1:02d}" for i in range(n)]
    df = pd.DataFrame(
        {
            "open": close + rng.normal(0, 0.1, n),
            "high": close + np.abs(rng.normal(0, 0.3, n)),
            "low": close - np.abs(rng.normal(0, 0.3, n)),
            "close": close,
            "vol": rng.integers(1000, 9000, n).astype(float),
            "amount": rng.uniform(1e4, 1e5, n),
        },
        index=pd.Index(dates, name="trade_date"),
    )
    return df


# --------------------------- 算子层 ---------------------------


def test_safe_div_zero_denominator_is_nan():
    num = pd.Series([1.0, 2.0, 3.0])
    den = pd.Series([0.0, 1.0, 1e-12])
    out = safe_div(num, den)
    assert np.isnan(out.iloc[0])
    assert out.iloc[1] == 2.0
    assert np.isnan(out.iloc[2])


def test_sanitize_replaces_inf_and_clips():
    s = pd.Series([np.inf, -np.inf, CLIP_LIMIT * 2, 1.0], name="f")
    out = sanitize_factor_series(s)
    assert np.isnan(out.iloc[0]) and np.isnan(out.iloc[1])
    assert out.iloc[2] == CLIP_LIMIT
    assert out.iloc[3] == 1.0
    assert out.name == "f"


def test_delta_delay_semantics():
    s = pd.Series([1.0, 3.0, 6.0, 10.0])
    np.testing.assert_allclose(delta(s, 1).iloc[1:].values, [2.0, 3.0, 4.0])
    np.testing.assert_allclose(delay(s, 2).iloc[2:].values, [1.0, 3.0])


def test_ts_sum_respects_window():
    s = pd.Series([1.0, 2.0, 3.0, 4.0])
    out = ts_sum(s, 3)
    assert np.isnan(out.iloc[0]) and np.isnan(out.iloc[1])
    assert out.iloc[2] == 6.0
    assert out.iloc[3] == 9.0


def test_ts_rank_in_unit_interval_and_full_window_nan():
    s = pd.Series([1.0, 3.0, 2.0, 5.0, 4.0])
    out = ts_rank(s, 3)
    assert np.isnan(out.iloc[0]) and np.isnan(out.iloc[1])
    tail = out.dropna()
    assert len(tail) > 0
    assert tail.between(0.0, 1.0).all()


def test_ts_argmax_first_occurrence_on_tie():
    s = pd.Series([1.0, 5.0, 5.0, 2.0])
    out = ts_argmax(s, 4)
    # 并列最大值（索引1、2）取首次出现 => 1
    assert out.iloc[-1] == 1.0


def test_ts_decay_linear_weights_recent_more():
    s = pd.Series([1.0, 1.0, 1.0, 10.0])
    out = ts_decay_linear(s, 4).iloc[-1]
    # weights [1,2,3,4]/10 -> (1+2+3+40)/10 = 4.6
    assert out == pytest.approx(4.6)


def test_ts_corr_perfect_positive():
    a = pd.Series([1.0, 2.0, 3.0, 4.0, 5.0])
    out = ts_corr(a, a * 2.0, 5)
    assert out.iloc[-1] == pytest.approx(1.0)


def test_volume_of_prefers_vol_column(ohlcv_df):
    vol = volume_of(ohlcv_df)
    np.testing.assert_allclose(vol.values, ohlcv_df["vol"].values)


# --------------------------- 因子注册 ---------------------------


EXPECTED = {
    "alpha006",
    "alpha007",
    "alpha009",
    "alpha012",
    "alpha026",
    "alpha035",
    "alpha043",
    "alpha046",
    "alpha051",
    "alpha084",
    "alpha_custom_decaylinear_mom",
    "alpha_custom_argmax_recent",
}


def test_alpha101_factors_registered():
    names = {f.name for f in FactorLibrary.all()}
    assert EXPECTED.issubset(names)


def test_alpha101_factor_required_fields_use_vol():
    for name in EXPECTED:
        spec = FactorLibrary.get(name)
        assert spec is not None
        assert "volume" not in spec.required_fields
        for field in spec.required_fields:
            assert field in {"open", "high", "low", "close", "vol"}


def test_all_alpha101_factors_finite_and_aligned(ohlcv_df):
    for name in EXPECTED:
        spec = FactorLibrary.get(name)
        series = spec.compute_func(ohlcv_df)
        assert isinstance(series, pd.Series), name
        assert series.index.equals(ohlcv_df.index), name
        assert not np.isinf(series.dropna().values).any(), name


def test_alpha007_no_lookahead(ohlcv_df):
    """截断后重算，最后一根因子值应与全量计算一致（纯时序无未来函数）。"""
    spec = FactorLibrary.get("alpha007")
    full = spec.compute_func(ohlcv_df).iloc[-1]
    truncated = spec.compute_func(ohlcv_df.iloc[:-1].copy()).iloc[-1]
    assert full == pytest.approx(truncated)
