# -*- coding: utf-8 -*-
"""
因子有效性评估（IC / RankIC / 分层回测）
=========================================================

借鉴 ``quantopian/alphalens`` 与 ``microsoft/qlib`` 的因子分析方法，纯 pandas
实现，无外部重依赖。用于衡量"因子值是否能预测未来收益"，把因子权重从静态
配置升级为数据驱动提供量化依据。

数据契约（long-format DataFrame）：
    trade_date : 交易日（str 或 datetime）
    ts_code    : 标的代码
    factor     : 因子值（调用方传入的列名）
    fwd_return : 前瞻收益（调用方传入的列名，小数，如 0.02 = +2%）

**边界声明**：``compute_forward_returns`` 用 ``shift(-periods)`` 构造的是
"从 t 到 t+N 的真实未来收益"，这是**事后因子评估**的标准做法（与 alphalens
一致），**仅用于研究**，不得作为交易信号或回测权益曲线的输入。交易路径必须
继续使用本仓库严格的 T+1 / point-in-time 数据链路。

参考：alphalens (MIT / BSD-3), qlib (MIT)。
"""

from __future__ import annotations

from typing import Dict, List, Sequence

import numpy as np
import pandas as pd

REQUIRED_COLUMNS = ("trade_date", "ts_code")


def compute_forward_returns(
    close_panel: pd.DataFrame,
    periods: Sequence[int] = (1, 5, 10),
) -> pd.DataFrame:
    """从宽表收盘价面板构造前瞻收益（long-format，评估专用）。

    Args:
        close_panel: index=trade_date（升序），columns=ts_code，values=收盘价。
        periods: 前瞻天数集合。

    Returns:
        DataFrame[trade_date, ts_code, period, fwd_return]
    """
    if close_panel.empty:
        return pd.DataFrame(columns=["trade_date", "ts_code", "period", "fwd_return"])

    panel = close_panel.sort_index()
    frames: List[pd.DataFrame] = []
    for period in periods:
        # t 日买入、t+period 日卖出的简单收益；未来端点为 NaN（尾部自然缺失）。
        fwd = panel.shift(-int(period)) / panel - 1.0
        long = fwd.stack().rename("fwd_return").reset_index()
        long.columns = ["trade_date", "ts_code", "fwd_return"]
        long["period"] = int(period)
        frames.append(long.dropna(subset=["fwd_return"]))

    if not frames:
        return pd.DataFrame(columns=["trade_date", "ts_code", "period", "fwd_return"])
    return pd.concat(frames, ignore_index=True)


def _validate(df: pd.DataFrame, factor_col: str, return_col: str) -> None:
    missing = [c for c in (*REQUIRED_COLUMNS, factor_col, return_col) if c not in df.columns]
    if missing:
        raise ValueError(f"因子评估数据缺少列: {missing}")


def compute_ic_series(
    df: pd.DataFrame,
    factor_col: str = "factor",
    return_col: str = "fwd_return",
    *,
    method: str = "pearson",
    min_cross_section: int = 5,
) -> pd.Series:
    """逐交易日计算截面 IC。

    method="pearson" 为 IC（线性相关），"spearman" 为 RankIC（秩相关）。
    样本数 < min_cross_section 或因子/收益恒定的日期返回 NaN 并跳过。
    """
    _validate(df, factor_col, return_col)
    if method not in {"pearson", "spearman"}:
        raise ValueError(f"不支持的 IC 方法: {method}")

    work = df[[*REQUIRED_COLUMNS, factor_col, return_col]].dropna(
        subset=[factor_col, return_col]
    )
    records: List[tuple] = []
    for date, group in work.groupby("trade_date", sort=True):
        if len(group) < max(2, min_cross_section):
            continue
        f = group[factor_col].astype(float)
        r = group[return_col].astype(float)
        if method == "spearman":
            f, r = f.rank(), r.rank()
        if f.std(ddof=0) == 0 or r.std(ddof=0) == 0:
            continue
        ic = float(f.corr(r))
        if np.isfinite(ic):
            records.append((date, ic))

    if not records:
        return pd.Series(dtype="float64", name="ic")
    dates, values = zip(*records, strict=True)
    return pd.Series(values, index=pd.Index(dates, name="trade_date"), name="ic")


def summarize_ic(ic_series: pd.Series) -> Dict[str, float]:
    """汇总 IC 序列：均值、标准差、ICIR、t 统计量、正 IC 占比。

    ICIR = mean/std（信息比率）；t = ICIR * sqrt(N)。
    """
    cleaned = ic_series.dropna()
    n = int(cleaned.size)
    if n == 0:
        return {
            "ic_mean": 0.0,
            "ic_std": 0.0,
            "icir": 0.0,
            "t_stat": 0.0,
            "positive_ratio": 0.0,
            "n_periods": 0,
        }
    mean = float(cleaned.mean())
    std = float(cleaned.std(ddof=1)) if n > 1 else 0.0
    icir = mean / std if std > 0 else 0.0
    t_stat = icir * np.sqrt(n) if std > 0 else 0.0
    return {
        "ic_mean": mean,
        "ic_std": std,
        "icir": float(icir),
        "t_stat": float(t_stat),
        "positive_ratio": float((cleaned > 0).mean()),
        "n_periods": n,
    }


def compute_layered_returns(
    df: pd.DataFrame,
    factor_col: str = "factor",
    return_col: str = "fwd_return",
    *,
    n_layers: int = 5,
    min_cross_section: int = 5,
) -> pd.DataFrame:
    """分层回测：每个交易日按因子值分 N 层，统计各层平均前瞻收益。

    因子值越大分到越高层（layer 编号 1..N，N 为最高）。
    返回 DataFrame[layer, mean_return, median_return, n_obs]。
    """
    _validate(df, factor_col, return_col)
    if n_layers < 2:
        raise ValueError("n_layers 必须 >= 2")

    work = df[[*REQUIRED_COLUMNS, factor_col, return_col]].dropna(
        subset=[factor_col, return_col]
    ).copy()
    layer_rows: List[pd.DataFrame] = []
    for date, group in work.groupby("trade_date", sort=True):
        if len(group) < max(n_layers, min_cross_section):
            continue
        # rank(pct) 分层，避免因子值重复导致的分箱边界问题。
        pct = group[factor_col].rank(pct=True, method="first")
        layer = np.ceil(pct * n_layers).astype(int).clip(1, n_layers)
        tagged = group.assign(_layer=layer)
        agg = tagged.groupby("_layer")[return_col].agg(["mean", "median", "count"])
        agg = agg.rename(columns={"mean": "mean_return", "median": "median_return", "count": "n_obs"})
        agg["layer"] = agg.index
        agg["trade_date"] = date
        layer_rows.append(agg.reset_index(drop=True))

    if not layer_rows:
        return pd.DataFrame(columns=["layer", "mean_return", "median_return", "n_obs"])

    all_rows = pd.concat(layer_rows, ignore_index=True)
    summary = (
        all_rows.groupby("layer")
        .agg(
            mean_return=("mean_return", "mean"),
            median_return=("median_return", "mean"),
            n_obs=("n_obs", "sum"),
        )
        .reset_index()
        .sort_values("layer")
    )
    return summary


def evaluate_factor(
    df: pd.DataFrame,
    factor_col: str = "factor",
    return_col: str = "fwd_return",
    *,
    n_layers: int = 5,
) -> Dict[str, object]:
    """因子综合评估入口：IC / RankIC 摘要 + 分层收益 + 多空单调性。

    Returns:
        dict:
            ic / rank_ic : summarize_ic 结果
            layers       : 分层回测 DataFrame
            long_short   : 最高层 - 最低层平均收益
            monotonic    : 分层收益是否随 layer 单调递增（含非负斜率判定）
    """
    ic = compute_ic_series(df, factor_col, return_col, method="pearson")
    rank_ic = compute_ic_series(df, factor_col, return_col, method="spearman")
    layers = compute_layered_returns(df, factor_col, return_col, n_layers=n_layers)

    long_short = 0.0
    monotonic = False
    if not layers.empty and len(layers) >= 2:
        means = layers["mean_return"].to_numpy(dtype=float)
        long_short = float(means[-1] - means[0])
        diffs = np.diff(means)
        monotonic = bool(np.all(diffs >= -1e-12))

    return {
        "ic": summarize_ic(ic),
        "rank_ic": summarize_ic(rank_ic),
        "layers": layers,
        "long_short": long_short,
        "monotonic": monotonic,
    }


__all__ = [
    "compute_forward_returns",
    "compute_ic_series",
    "summarize_ic",
    "compute_layered_returns",
    "evaluate_factor",
]
