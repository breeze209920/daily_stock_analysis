# -*- coding: utf-8 -*-
"""扫描链路 numpy 化的等价性守卫。

``QuantDataEngine._calculate_indicators`` 与 ``market_scan_service`` 的尾部统计已从
pandas ``rolling``/``ewm``/逐列插入改为 numpy 原语 + 一次组装（单股 ~8.3ms → ~1.4ms）。
这里用 pandas 参考实现钉住数值口径：允许 ``src/utils/indicators.py`` 文档中说明的
几 ULP 级差异（容差 1e-9），但字段名、顺序、列数、清洗规则（断层跌幅 / 长期停牌）
必须与参考实现一致。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.services.market_scan_service import _calc_volatility, _count_golden_crosses
from src.services.quant.quant_data_engine import QuantDataEngine
from src.utils.indicators import annualized_volatility, wilder_rsi


def _make_df(n: int = 130, *, nan_rows=(), string_date: bool = False) -> pd.DataFrame:
    rng = np.random.default_rng(42)
    close = 10.0 + np.cumsum(rng.normal(0, 0.08, n))
    open_ = close - 0.03
    high = close + 0.12
    low = close - 0.12
    volume = rng.integers(10_000, 50_000, n).astype(float)
    dates = pd.date_range("2025-01-02", periods=n, freq="B")
    df = pd.DataFrame({
        "date": dates.strftime("%Y-%m-%d") if string_date else dates,
        "open": open_, "high": high, "low": low, "close": close, "volume": volume,
    })
    for row in nan_rows:
        df.loc[row, ["open", "high", "low", "close"]] = np.nan
    return df


def _pandas_reference(df: pd.DataFrame) -> pd.DataFrame:
    """原 pandas 实现（仅用于比对，不参与生产路径）。"""
    df = df.copy()
    if "date" in df.columns:
        df["date"] = pd.to_datetime(df["date"])
        df = df.sort_values("date").reset_index(drop=True)
    close = pd.to_numeric(df["close"], errors="coerce")
    df = df.ffill(limit=3)
    high = pd.to_numeric(df["high"], errors="coerce")
    low = pd.to_numeric(df["low"], errors="coerce")
    volume = pd.to_numeric(df["volume"], errors="coerce")
    for p in (5, 10, 20, 60):
        df[f"MA{p}"] = close.rolling(p).mean()
    from src.utils.indicators import macd

    df["MACD_line"], df["MACD_signal"], df["MACD_hist"] = macd(close)
    low_min = low.rolling(9).min()
    high_max = high.rolling(9).max()
    df["RSV"] = 100 * (close - low_min) / (high_max - low_min + 1e-8)
    df["K"] = df["RSV"].ewm(com=2, adjust=False).mean()
    df["D"] = df["K"].ewm(com=2, adjust=False).mean()
    df["J"] = 3 * df["K"] - 2 * df["D"]
    df["RSI14"] = wilder_rsi(close, 14)
    df["Momentum20"] = close.pct_change(periods=20) * 100
    df["Momentum60"] = close.pct_change(periods=60) * 100
    df["VolRatio"] = volume / (volume.rolling(5).mean().shift(1) + 1e-8)
    df["High20"] = high.rolling(20).max()
    return df


_INDICATOR_COLUMNS = [
    "MA5", "MA10", "MA20", "MA60", "MACD_line", "MACD_signal", "MACD_hist",
    "RSV", "K", "D", "J", "RSI14", "Momentum20", "Momentum60", "VolRatio", "High20",
]


@pytest.mark.parametrize("kwargs", [
    {},
    {"string_date": True},
    {"nan_rows": (60, 61, 62, 63, 64)},  # ffill(limit=3) 后仍留缺口 → ewm 回退 pandas 口径
])
def test_calculate_indicators_matches_pandas_reference(kwargs):
    engine = QuantDataEngine(config_payload={})
    df = _make_df(**kwargs)
    out = engine._calculate_indicators(df)
    ref = _pandas_reference(df)

    assert not out.empty
    assert list(out.columns) == list(ref.columns)
    assert list(out.columns)[-16:] == _INDICATOR_COLUMNS
    for column in _INDICATOR_COLUMNS:
        np.testing.assert_allclose(
            out[column].to_numpy(dtype=float),
            ref[column].to_numpy(dtype=float),
            rtol=1e-9, atol=1e-9, equal_nan=True,
            err_msg=f"column {column} diverged from pandas reference",
        )


def test_calculate_indicators_filters_anomalies_like_before():
    engine = QuantDataEngine(config_payload={})
    df = _make_df()
    # 近 20 日内出现 >25% 断层跌幅 → 直接抛弃
    df.loc[125:, ["open", "high", "low", "close"]] *= 0.6
    assert engine._calculate_indicators(df).empty

    # 长期停牌（>3 天缺失）→ 同样抛弃
    suspended = _make_df(nan_rows=tuple(range(100, 128)))
    assert engine._calculate_indicators(suspended).empty


def test_calculate_indicators_keeps_unsorted_dates_sorted():
    engine = QuantDataEngine(config_payload={})
    df = _make_df().sample(frac=1.0, random_state=7).reset_index(drop=True)
    out = engine._calculate_indicators(df)
    assert out["date"].is_monotonic_increasing
    assert list(out.index) == list(range(len(out)))


def test_count_golden_crosses_matches_pandas_reference():
    df = _make_df(n=160)
    close = df["close"]
    ma5, ma10, ma20 = close.rolling(5).mean(), close.rolling(10).mean(), close.rolling(20).mean()
    expected = 0
    for diff, lookback in ((ma5 - ma10, 10), (ma10 - ma20, 10)):
        for i in range(max(1, len(diff) - lookback), len(diff)):
            if diff.iloc[i - 1] <= 0 < diff.iloc[i]:
                expected += 1
                break
    from src.utils.indicators import macd

    _, _, hist = macd(close)
    for i in range(max(1, len(hist) - 5), len(hist)):
        if hist.iloc[i - 1] <= 0 < hist.iloc[i]:
            expected += 1
            break
    low_min = df["low"].rolling(9).min()
    high_max = df["high"].rolling(9).max()
    rsv = 100 * (close - low_min) / (high_max - low_min + 1e-8)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    diff_kd = k - d
    for i in range(max(1, len(diff_kd) - 5), len(diff_kd)):
        if diff_kd.iloc[i - 1] <= 0 < diff_kd.iloc[i]:
            expected += 1
            break
    rsi = wilder_rsi(close, 14)
    for i in range(max(1, len(rsi) - 5), len(rsi)):
        if rsi.iloc[i - 1] <= 46.38 and rsi.iloc[i] >= 49.65:
            expected += 1
            break

    assert _count_golden_crosses(df) == expected


def test_calc_volatility_matches_annualized_volatility():
    close = pd.Series(10.0 + np.cumsum(np.random.default_rng(3).normal(0, 0.1, 60)))
    assert _calc_volatility(close, days=30) == pytest.approx(
        annualized_volatility(close.tail(30)), rel=1e-9
    )
    # 样本不足返回哨兵值
    assert _calc_volatility(close.head(8), days=30) == pytest.approx(0.999)
