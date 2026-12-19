# -*- coding: utf-8 -*-
"""因子有效性评估测试（IC / RankIC / 分层回测）。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.core.factors.factor_evaluation import (
    compute_forward_returns,
    compute_ic_series,
    compute_layered_returns,
    evaluate_factor,
    summarize_ic,
)


def _panel(seed: int = 7, n_dates: int = 30, n_stocks: int = 20) -> pd.DataFrame:
    """构造因子与未来收益正相关的 long-format 面板。"""
    rng = np.random.default_rng(seed)
    rows = []
    for d in range(n_dates):
        date = f"2026{d // 12 + 1:02d}{(d % 12) + 1:02d}"
        factor = rng.normal(size=n_stocks)
        # 未来收益与因子正相关 + 噪声
        fwd = 0.03 * factor + rng.normal(scale=0.01, size=n_stocks)
        for s in range(n_stocks):
            rows.append(
                {"trade_date": date, "ts_code": f"S{s:03d}", "factor": factor[s], "fwd_return": fwd[s]}
            )
    return pd.DataFrame(rows)


def test_compute_forward_returns_no_future_leak_at_tail():
    dates = pd.date_range("2026-01-01", periods=5)
    panel = pd.DataFrame(
        {"A": [10.0, 11.0, 12.0, 13.0, 14.0]},
        index=dates,
    )
    out = compute_forward_returns(panel, periods=(1, 2))
    assert set(out["period"]) == {1, 2}
    # 最后 1 日的 period=1 无未来价格，被剔除；倒数第 1 日的 period=1 应缺失。
    p1 = out[out["period"] == 1]
    assert str(pd.Timestamp("2026-01-05")) not in set(p1["trade_date"].astype(str))
    # 首日 period=1 收益 = 11/10 - 1 = 0.1
    first = p1[p1["trade_date"] == dates[0]]["fwd_return"].iloc[0]
    assert first == pytest.approx(0.1)


def test_ic_is_positive_for_predictive_factor():
    df = _panel()
    ic = compute_ic_series(df)
    assert len(ic) > 0
    assert ic.mean() > 0.5, f"IC 应显著为正，实际 {ic.mean()}"


def test_rank_ic_positive():
    df = _panel()
    ric = compute_ic_series(df, method="spearman")
    assert ric.mean() > 0.4


def test_ic_near_zero_for_random_factor():
    rng = np.random.default_rng(99)
    rows = []
    for d in range(40):
        date = f"2026{d // 12 + 1:02d}{(d % 12) + 1:02d}"
        f = rng.normal(size=30)
        r = rng.normal(size=30)  # 独立噪声
        for s in range(30):
            rows.append({"trade_date": date, "ts_code": f"S{s}", "factor": f[s], "fwd_return": r[s]})
    ic = compute_ic_series(pd.DataFrame(rows))
    assert abs(ic.mean()) < 0.15


def test_summarize_ic_empty_and_fields():
    empty = summarize_ic(pd.Series(dtype="float64"))
    assert empty["n_periods"] == 0
    assert empty["ic_mean"] == 0.0
    summary = summarize_ic(pd.Series([0.1, 0.2, -0.05, 0.3]))
    assert set(summary) == {"ic_mean", "ic_std", "icir", "t_stat", "positive_ratio", "n_periods"}
    assert summary["positive_ratio"] == pytest.approx(0.75)
    assert summary["n_periods"] == 4


def test_layered_returns_monotonic_for_predictive_factor():
    df = _panel()
    layers = compute_layered_returns(df, n_layers=5)
    assert len(layers) == 5
    means = layers["mean_return"].tolist()
    assert means == sorted(means), f"分层收益应单调递增: {means}"
    assert means[-1] > means[0]


def test_evaluate_factor_returns_full_report():
    df = _panel()
    report = evaluate_factor(df, n_layers=5)
    assert report["ic"]["ic_mean"] > 0.5
    assert report["rank_ic"]["ic_mean"] > 0.4
    assert report["long_short"] > 0
    assert isinstance(report["monotonic"], bool)
    assert isinstance(report["layers"], pd.DataFrame)


def test_evaluate_factor_missing_column_raises():
    df = _panel().drop(columns=["fwd_return"])
    with pytest.raises(ValueError, match="缺少列"):
        evaluate_factor(df)


def test_ic_skips_tiny_cross_sections():
    df = _panel(n_stocks=3)  # 小于默认 min_cross_section=5
    ic = compute_ic_series(df)
    assert len(ic) == 0
