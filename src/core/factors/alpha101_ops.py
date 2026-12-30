# -*- coding: utf-8 -*-
"""
Alpha101 时序算子（pandas 版）
=========================================================

移植自 ``yupoet/aurumq-rl`` 的 ``src/aurumq_rl/factors/alpha101/_ops.py``
（原实现基于 polars，针对全市场 panel 按 stock_code 分区）。

本系统横截面因子契约是 ``compute_func(df) -> pd.Series``，``df`` 为**单只股票**
按 ``trade_date`` 索引的时间序列，因此这里只保留**纯时序算子**（不依赖横截面
rank 的算子），改为对单条 Series 直接计算，输入与输出 ``index`` 严格对齐。

区间语义与 aurumq-rl 保持一致：
- ``window`` 含当前行，滚动窗口长度为 N；
- 前 ``window-1`` 行为 NaN（等价 pandas ``rolling(min_periods=window)``）；
- ddof=1 样本标准差，与 polars ``rolling_std`` 一致。

数值防护（对齐 aurumq-rl 的 ``safe_div`` / ``sanitize_factor_series`` 设计）：
A 股一字板、停牌、零成交量会产生除零/常数窗口，因子若产生 inf 会污染下游
``np.percentile`` 与横截面 z-score。这里在算子层就地消除，而不是只在出口裁剪：
- ``safe_div``：|分母| < eps 返回 NaN，而非 inf；
- ``sanitize_factor_series``：inf → NaN，有限值裁剪到 ±CLIP_LIMIT。

参考：Kakushadze (2015) "101 Formulaic Alphas", arXiv:1601.00991。
许可证：上游 MIT（Copyright (c) 2026 Paris Yu），本文件为语义移植。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

EPS_DIV: float = 1e-9
"""safe_div 的分母下限：|den| < eps 视为不可除。"""

CLIP_LIMIT: float = 1.0e6
"""因子出口裁剪阈值，与 aurumq-rl FACTOR_CLIP_LIMIT 一致。"""


def safe_div(num: pd.Series, den: pd.Series, eps: float = EPS_DIV) -> pd.Series:
    """分母绝对值小于 ``eps`` 时返回 NaN，inf 也归一为 NaN。"""
    den_series = den if isinstance(den, pd.Series) else pd.Series(den, index=num.index)
    safe_den = den_series.where(den_series.abs() > eps, np.nan)
    return (num / safe_den).replace([np.inf, -np.inf], np.nan)


def sanitize_factor_series(s: pd.Series, clip_limit: float = CLIP_LIMIT) -> pd.Series:
    """inf → NaN，有限值裁剪到 ±clip_limit（对齐 aurumq 出口 sanitizer）。"""
    cleaned = s.replace([np.inf, -np.inf], np.nan).clip(-clip_limit, clip_limit)
    cleaned.name = s.name
    return cleaned


def delta(s: pd.Series, periods: int) -> pd.Series:
    """``s - s.shift(periods)``（逐股票，这里 s 即单只股票序列）。"""
    return s - s.shift(periods)


def delay(s: pd.Series, periods: int) -> pd.Series:
    """``s.shift(periods)``。"""
    return s.shift(periods)


def ts_sum(s: pd.Series, window: int) -> pd.Series:
    return s.rolling(window, min_periods=window).sum()


def ts_mean(s: pd.Series, window: int) -> pd.Series:
    return s.rolling(window, min_periods=window).mean()


def ts_std(s: pd.Series, window: int) -> pd.Series:
    return s.rolling(window, min_periods=window).std(ddof=1)


def ts_min(s: pd.Series, window: int) -> pd.Series:
    return s.rolling(window, min_periods=window).min()


def ts_max(s: pd.Series, window: int) -> pd.Series:
    return s.rolling(window, min_periods=window).max()


def ts_corr(x: pd.Series, y: pd.Series, window: int) -> pd.Series:
    return x.rolling(window, min_periods=window).corr(y)


def ts_cov(x: pd.Series, y: pd.Series, window: int) -> pd.Series:
    return x.rolling(window, min_periods=window).cov(y)


def _arg_extreme(s: pd.Series, window: int, *, kind: str) -> pd.Series:
    """窗口内极值位置（0..window-1），并列取**首次**出现（对齐 aurumq-rl）。"""
    if kind == "max":

        def fn(a):
            return float(np.argmax(a)) if not np.isnan(a).any() else np.nan
    else:

        def fn(a):
            return float(np.argmin(a)) if not np.isnan(a).any() else np.nan
    return s.rolling(window, min_periods=window).apply(fn, raw=True)


def ts_argmax(s: pd.Series, window: int) -> pd.Series:
    """窗口内最大值位置；并列取首次出现（0=最老，window-1=最新）。"""
    return _arg_extreme(s, window, kind="max")


def ts_argmin(s: pd.Series, window: int) -> pd.Series:
    """窗口内最小值位置；并列取首次出现。"""
    return _arg_extreme(s, window, kind="min")


def ts_rank(s: pd.Series, window: int) -> pd.Series:
    """当前值在最近 window 行的分位排名，归一到 [0, 1]。

    使用 average 口径处理并列（与 polars ``rank(method='average')`` 一致）。
    含 NaN 的窗口返回 NaN。
    """

    def _rank_last(a: np.ndarray) -> float:
        if np.isnan(a).any():
            return np.nan
        last = a[-1]
        avg_rank = (a < last).sum() + (a == last).sum() / 2.0 + 0.5
        return (avg_rank - 1.0) / (window - 1) if window > 1 else 0.0

    return s.rolling(window, min_periods=window).apply(_rank_last, raw=True)


def ts_decay_linear(s: pd.Series, window: int) -> pd.Series:
    """线性衰减加权均值：最新行权重 window，最老行权重 1。"""
    weights = np.arange(1, window + 1, dtype=float)
    weights /= weights.sum()

    def _weighted(a: np.ndarray) -> float:
        if np.isnan(a).any():
            return np.nan
        return float(np.dot(a, weights))

    return s.rolling(window, min_periods=window).apply(_weighted, raw=True)


def signed_power(s: pd.Series, exponent: float, exp_cap: float = 3.0) -> pd.Series:
    """保号幂 ``sign(x) * |x|^exp``，指数裁剪到 ±exp_cap 防止溢出。"""
    exp = float(np.clip(exponent, -exp_cap, exp_cap))
    return np.sign(s) * np.power(np.abs(s), exp)


def volume_of(df: pd.DataFrame) -> pd.Series:
    """成交量列适配：本系统 daily 用 ``vol``，外部/测试常用 ``volume``。"""
    col = "vol" if "vol" in df.columns else "volume"
    return df[col].astype(float)


def returns_of(close: pd.Series) -> pd.Series:
    """简单收益率（aurumq panel 的 ``returns`` 列等价物）。"""
    return close.pct_change(fill_method=None)


__all__ = [
    "EPS_DIV",
    "CLIP_LIMIT",
    "safe_div",
    "sanitize_factor_series",
    "delta",
    "delay",
    "ts_sum",
    "ts_mean",
    "ts_std",
    "ts_min",
    "ts_max",
    "ts_corr",
    "ts_cov",
    "ts_argmax",
    "ts_argmin",
    "ts_rank",
    "ts_decay_linear",
    "signed_power",
    "volume_of",
    "returns_of",
]
