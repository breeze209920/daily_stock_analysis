# -*- coding: utf-8 -*-
"""
Alpha101 横截面因子（纯时序子集）
=========================================================

移植自 ``yupoet/aurumq-rl`` 的 Alpha101 因子库（Kakushadze 2015），
只选取**仅依赖时序算子**、可在单只股票 df 上计算的子集。带横截面 rank 的
因子（如 alpha002/003/013 等）需要全市场同日数据，不在本模块范围。

每个因子返回一个与 df.index 对齐的 ``pd.Series``，通过
``FactorLibrary.register(FactorDefinition(...))`` 注册，进而在
``FactorRegistry`` 中自动投影为 CROSS_SECTION 因子，被 ``FactorEngine`` 消费。

设计约束：
- 不新增平行注册体系：复用 ``factor_library.py`` 的 ``FactorDefinition``。
- 数值防护：所有因子出口统一 ``sanitize_factor_series``（inf→NaN、±1e6 裁剪）。
- 成交量列：本系统 daily 表列为 ``vol``（见 factor_engine._load_daily_data），
  因此 required_fields 用 ``vol``；``volume_of`` 仅作计算期兼容。
- direction 语义：上游 ``reverse`` 表示原始 Alpha 的反向；这里公式已含 -1 号，
  按"值越大越优"设 asc，与 FactorEngine 打分器一致。

参考：arXiv:1601.00991；上游 MIT 许可证（Copyright (c) 2026 Paris Yu）。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.agent_common.enums import FactorCategory
from src.core.factors.alpha101_ops import (
    delta,
    delay,
    returns_of,
    sanitize_factor_series,
    signed_power,
    ts_argmax,
    ts_corr,
    ts_decay_linear,
    ts_max,
    ts_min,
    ts_rank,
    ts_sum,
    volume_of,
)
from src.nodes.backtest_engine.factor_selection.factor_library import (
    FactorDefinition,
    FactorLibrary,
)


# ---------------------------------------------------------------------------
# 纯时序 Alpha101 因子函数：df -> pd.Series
# ---------------------------------------------------------------------------


def alpha006(df: pd.DataFrame) -> pd.Series:
    """Alpha #006: -1 * corr(open, volume, 10)。"""
    return -1.0 * ts_corr(df["open"].astype(float), volume_of(df), 10)


def alpha007(df: pd.DataFrame) -> pd.Series:
    """Alpha #007: adv20<vol 时 -ts_rank(|Δclose,7|,60)*sign(Δclose,7)，否则 -1。"""
    close = df["close"].astype(float)
    vol = volume_of(df)
    adv20 = ts_sum(vol, 20) / 20.0
    d7 = delta(close, 7)
    rank60 = ts_rank(d7.abs(), 60)
    branch = -1.0 * rank60 * np.sign(d7)
    return branch.where(adv20 < vol, -1.0)


def alpha009(df: pd.DataFrame) -> pd.Series:
    """Alpha #009: 趋势确认的一日反转（5 日窗口）。"""
    d1 = delta(df["close"].astype(float), 1)
    inner = d1.where(ts_max(d1, 5) < 0.0, -1.0 * d1)
    return d1.where(ts_min(d1, 5) > 0.0, inner)


def alpha012(df: pd.DataFrame) -> pd.Series:
    """Alpha #012: sign(Δvolume,1) * (-Δclose,1)。"""
    return np.sign(delta(volume_of(df), 1)) * (-1.0 * delta(df["close"].astype(float), 1))


def alpha026(df: pd.DataFrame) -> pd.Series:
    """Alpha #026: -1 * ts_max(corr(ts_rank(vol,5), ts_rank(high,5), 5), 3)。"""
    vol_rank = ts_rank(volume_of(df), 5)
    high_rank = ts_rank(df["high"].astype(float), 5)
    return -1.0 * ts_max(ts_corr(vol_rank, high_rank, 5), 3)


def alpha035(df: pd.DataFrame) -> pd.Series:
    """Alpha #035: ts_rank(vol,32)*(1-ts_rank(close+high-low,16))*(1-ts_rank(returns,32))。"""
    close = df["close"].astype(float)
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    return (
        ts_rank(volume_of(df), 32)
        * (1.0 - ts_rank(close + high - low, 16))
        * (1.0 - ts_rank(returns_of(close), 32))
    )


def alpha043(df: pd.DataFrame) -> pd.Series:
    """Alpha #043: ts_rank(vol/adv20,20) * ts_rank(-Δclose,7,8)。"""
    close = df["close"].astype(float)
    vol = volume_of(df)
    adv20 = ts_sum(vol, 20) / 20.0
    vol_surge = ts_rank(vol / adv20.replace(0, np.nan), 20)
    decline = ts_rank(-1.0 * delta(close, 7), 8)
    return vol_surge * decline


def alpha046(df: pd.DataFrame) -> pd.Series:
    """Alpha #046: 趋势曲率三分支的一日反转。"""
    close = df["close"].astype(float)
    seg_a = (delay(close, 20) - delay(close, 10)) / 10.0
    seg_b = (delay(close, 10) - close) / 10.0
    curvature = seg_a - seg_b
    daily_rev = -1.0 * (close - delay(close, 1))
    result = daily_rev.mask(curvature < 0.0, 1.0)
    return result.mask(curvature > 0.25, -1.0)


def alpha051(df: pd.DataFrame) -> pd.Series:
    """Alpha #051: 趋势曲率条件反转（< -0.05 记 1，否则一日反转）。"""
    close = df["close"].astype(float)
    seg_a = (delay(close, 20) - delay(close, 10)) / 10.0
    seg_b = (delay(close, 10) - close) / 10.0
    curvature = seg_a - seg_b
    daily_rev = -1.0 * (close - delay(close, 1))
    return daily_rev.mask(curvature < -0.05, 1.0)


def alpha084(df: pd.DataFrame) -> pd.Series:
    """Alpha #084: ts_rank(典型价-15日高点,21)。

    本系统无 vwap 列，采用典型价 (high+low+close)/3 近似；上游指数线性化为 1，
    signed_power(x,1)=x，故等价于 ts_rank 本身。
    """
    typical = (
        df["high"].astype(float) + df["low"].astype(float) + df["close"].astype(float)
    ) / 3.0
    return signed_power(ts_rank(typical - ts_max(typical, 15), 21), 1.0)


def alpha_custom_decaylinear_mom(df: pd.DataFrame) -> pd.Series:
    """自定义: 10 日线性衰减加权收益动量。"""
    return ts_decay_linear(returns_of(df["close"].astype(float)), 10)


def alpha_custom_argmax_recent(df: pd.DataFrame) -> pd.Series:
    """自定义: 20 日内最高价距今位置的 20 日排名（越近越高）。"""
    return ts_rank(ts_argmax(df["close"].astype(float), 20), 20)


# ---------------------------------------------------------------------------
# 注册到现有 FactorLibrary（不新增平行注册体系）
# ---------------------------------------------------------------------------


def _register(
    name: str,
    display_name: str,
    description: str,
    compute_func,
    required_fields: list[str],
    lookback_days: int,
) -> None:
    """统一注册 + 出口 sanitize 包装，避免每个因子重复写防护。"""

    def _guarded(df: pd.DataFrame) -> pd.Series:
        raw = compute_func(df)
        if not isinstance(raw, pd.Series):
            raw = pd.Series(raw, index=df.index)
        return sanitize_factor_series(raw)

    _guarded.__name__ = f"{name}_guarded"
    _guarded.__doc__ = compute_func.__doc__

    FactorLibrary.register(
        FactorDefinition(
            name=name,
            display_name=display_name,
            category=FactorCategory.TECHNICAL,
            description=description,
            direction="asc",
            data_source="daily",
            required_fields=required_fields,
            compute_func=_guarded,
            lookback_days=lookback_days,
        )
    )


_OHLC = ["open", "high", "low", "close"]
_OHLCV = _OHLC + ["vol"]

_REGISTRY = [
    ("alpha006", "Alpha006 量价背离", "开收与成交量10日相关性取反", alpha006, _OHLCV, 30),
    ("alpha007", "Alpha007 放量动量反转", "放量时60日绝对动量排名×方向", alpha007, ["close", "vol"], 70),
    ("alpha009", "Alpha009 趋势确认反转", "趋势一致跟随、震荡反向的一日变化", alpha009, ["close"], 15),
    ("alpha012", "Alpha012 量动价反", "成交量方向×价格反向变化", alpha012, ["close", "vol"], 10),
    ("alpha026", "Alpha026 量高相关极值", "量价排名相关3日最大值取反", alpha026, ["high", "vol"], 30),
    ("alpha035", "Alpha035 三维动量衰减", "量排名×区间反转×收益反转", alpha035, _OHLCV, 45),
    ("alpha043", "Alpha043 放量下跌排名", "量能放大排名×下跌动量排名", alpha043, ["close", "vol"], 35),
    ("alpha046", "Alpha046 曲率反转", "趋势曲率三分支的一日反转", alpha046, ["close"], 30),
    ("alpha051", "Alpha051 曲率弱势反转", "曲率低于-0.05时反向", alpha051, ["close"], 30),
    ("alpha084", "Alpha084 典型价位置", "典型价相对15日高点位置的21日排名", alpha084, _OHLC, 40),
    (
        "alpha_custom_decaylinear_mom",
        "Alpha自定义 衰减动量",
        "10日线性衰减加权收益动量",
        alpha_custom_decaylinear_mom,
        ["close"],
        20,
    ),
    (
        "alpha_custom_argmax_recent",
        "Alpha自定义 近期高点",
        "20日内最高价距今的相对位置排名",
        alpha_custom_argmax_recent,
        ["close"],
        30,
    ),
]


def register_alpha101_factors() -> int:
    """幂等注册全部纯时序 Alpha101 因子，返回本次注册数量。

    幂等依据：同名因子已存在时跳过（不覆盖），避免 import 多次冲突。
    """
    registered = 0
    for name, display, desc, func, fields, lookback in _REGISTRY:
        if FactorLibrary.get(name) is not None:
            continue
        _register(name, display, desc, func, fields, lookback)
        registered += 1
    return registered


register_alpha101_factors()

__all__ = ["register_alpha101_factors"]
