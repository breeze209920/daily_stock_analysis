# -*- coding: utf-8 -*-
"""个股 HLC 独立基准：把通用技术参数改为「该股自己的历史分布」。

设计约束
--------
1. **只用过去**：``estimate_baseline(frame, end_index=t)`` 只读取 ``frame[:t+1]``，
   绝不触碰 t 之后的一根 K 线；回测中 t 日收盘后计算，t+1 开盘才可能成交。
2. **不伪造行情**：缺失值以 NaN 参与统计并跳过，不做前视填充；样本不足时
   返回 ``available=False``，由上层门禁一票否决，而不是「用默认值凑一个信号」。
3. **基准是个股的**：ATR%、日内振幅、跳空、收盘位置、5 日涨幅、连阳天数、
   实现波动、回撤都来自该股自己的滚动窗口，阈值由这些分位数推导。

用途：给 :mod:`src.quant_lab.risk_gate` 提供 per-symbol 的止损、止盈、
入场过滤阈值，避免「同一套参数套所有股票」造成的适配偏差。
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from src.utils.indicators import atr, rolling_std

MIN_LOOKBACK = 30
DEFAULT_LOOKBACK = 60


@dataclass(frozen=True)
class BaselineConfig:
    """基准估计参数；这些是**估计器**参数，不是交易阈值（阈值见 SymbolThresholds）。"""

    lookback: int = DEFAULT_LOOKBACK
    atr_window: int = 14
    min_samples: int = MIN_LOOKBACK
    min_atr_pct: float = 0.20
    hard_atr_cap_pct: float = 9.0


@dataclass
class SymbolBaseline:
    """单只标的截至 ``as_of`` 收盘的 HLC 基准快照。"""

    code: str
    as_of: str
    samples: int
    available: bool
    atr_pct: float
    atr_pct_p20: float
    atr_pct_p50: float
    atr_pct_p80: float
    range_pct_p50: float
    range_pct_p90: float
    gap_abs_pct_p50: float
    gap_abs_pct_p90: float
    close_position_p50: float
    close_position_p90: float
    ret5_abs_pct_p90: float
    up_streak_p90: float
    realized_vol_p25: float
    realized_vol_p75: float
    realized_vol_now: float
    max_drawdown_pct: float
    limit_touch_rate: float
    reasons: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SymbolThresholds:
    """由个股基准推导的交易阈值（全部为该股专属，非全市场通用）。"""

    min_strength_score: float
    atr_pct_floor: float
    atr_pct_ceiling: float
    stop_pct: float
    take_profit_pct: float
    breakeven_after_r: float
    max_close_position: float
    max_gap_pct: float
    max_ret5_pct: float
    max_extension_atr: float
    max_hold_days: int
    cooldown_days: int

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _pct(values: np.ndarray, q: float, default: float) -> float:
    """安全分位数：全 NaN 时回退 default，不伪造行情。"""
    arr = np.asarray(values, dtype=float).ravel()
    arr = arr[np.isfinite(arr)]
    if arr.size == 0:
        return float(default)
    return float(np.percentile(arr, q))


def estimate_baseline(
    frame: pd.DataFrame,
    code: str = "",
    *,
    config: Optional[BaselineConfig] = None,
    end_index: Optional[int] = None,
) -> SymbolBaseline:
    """估计截至 ``end_index``（含）的个股基准；``end_index=None`` 表示最后一根。

    计算窗口固定为 ``frame[:end_index+1]`` 的最后 ``lookback`` 根，因此把
    ``end_index`` 之后的数据改成任意值都不会影响结果——这是无未来函数的硬保证。
    """
    cfg = config or BaselineConfig()
    if frame is None or frame.empty:
        raise ValueError("基准估计需要非空日线")
    last = int(end_index) if end_index is not None else len(frame) - 1
    if last < 0 or last >= len(frame):
        raise ValueError(f"end_index={last} 超出日线范围 0..{len(frame) - 1}")

    history = frame.iloc[: last + 1]
    window = history.tail(max(cfg.lookback, cfg.min_samples)).reset_index(drop=True)
    as_of = str(window.iloc[-1].get("date") or "")

    if len(window) < cfg.min_samples:
        return SymbolBaseline(
            code=code, as_of=as_of, samples=len(window), available=False,
            atr_pct=math.nan, atr_pct_p20=math.nan, atr_pct_p50=math.nan,
            atr_pct_p80=math.nan, range_pct_p50=math.nan, range_pct_p90=math.nan,
            gap_abs_pct_p50=math.nan, gap_abs_pct_p90=math.nan,
            close_position_p50=math.nan, close_position_p90=math.nan,
            ret5_abs_pct_p90=math.nan, up_streak_p90=math.nan,
            realized_vol_p25=math.nan, realized_vol_p75=math.nan,
            realized_vol_now=math.nan, max_drawdown_pct=math.nan,
            limit_touch_rate=math.nan, reasons=[f"样本不足（{len(window)} < {cfg.min_samples}）"],
        )

    close = pd.to_numeric(window["close"], errors="coerce").to_numpy(dtype=float)
    high = pd.to_numeric(window["high"], errors="coerce").to_numpy(dtype=float)
    low = pd.to_numeric(window["low"], errors="coerce").to_numpy(dtype=float)
    open_ = pd.to_numeric(window["open"], errors="coerce").to_numpy(dtype=float)
    volume = pd.to_numeric(window.get("volume", 0.0), errors="coerce").to_numpy(dtype=float)

    prev_close = np.empty_like(close)
    prev_close[0] = np.nan
    prev_close[1:] = close[:-1]

    with np.errstate(divide="ignore", invalid="ignore"):
        safe_close = np.where(close > 0, close, np.nan)
        range_pct = (high - low) / safe_close * 100.0
        gap_abs_pct = np.abs(open_ / prev_close - 1.0) * 100.0
        span = high - low
        close_position = np.where(span > 0, (close - low) / np.where(span > 0, span, 1.0), 0.5)
        ret1 = close / prev_close - 1.0
        ret5_abs_pct = np.abs(close / np.roll(close, 5) - 1.0) * 100.0
        ret5_abs_pct[:5] = np.nan
        limit_touch = np.abs(ret1) * 100.0 >= 9.7  # 触板/近板日：A 股主板 10% 口径

    atr_abs = np.asarray(atr(pd.Series(high), pd.Series(low), pd.Series(close), cfg.atr_window), dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        atr_pct = atr_abs / safe_close * 100.0

    daily_ret = pd.Series(ret1)
    realized_vol = np.asarray(
        rolling_std(daily_ret, 20, ddof=1) * math.sqrt(252.0) * 100.0, dtype=float
    )

    up_streak = np.zeros(len(close), dtype=float)
    streak = 0
    for i, value in enumerate(ret1):
        if np.isfinite(value) and value > 0:
            streak += 1
        elif np.isfinite(value) and value < 0:
            streak = 0
        up_streak[i] = streak

    running_max = np.maximum.accumulate(np.where(np.isfinite(close), close, -np.inf))
    with np.errstate(divide="ignore", invalid="ignore"):
        drawdown = (close / np.where(running_max > 0, running_max, np.nan) - 1.0) * 100.0
    max_drawdown = float(np.nanmin(drawdown)) if np.isfinite(drawdown).any() else 0.0

    atr_pct_series = atr_pct[np.isfinite(atr_pct)]
    current_atr_pct = float(atr_pct[-1]) if np.isfinite(atr_pct[-1]) else _pct(atr_pct, 50, math.nan)
    reasons: List[str] = []
    if atr_pct_series.size < cfg.atr_window:
        reasons.append("ATR 样本不足")
    if not np.isfinite(current_atr_pct) or current_atr_pct < cfg.min_atr_pct:
        reasons.append("ATR 过小或不可用")
    if np.isfinite(current_atr_pct) and current_atr_pct > cfg.hard_atr_cap_pct:
        reasons.append("波动超过全局安全上限")
    if np.isfinite(volume).any() and float(np.nanmax(volume)) <= 0:
        reasons.append("成交量全为 0")

    return SymbolBaseline(
        code=code,
        as_of=as_of,
        samples=len(window),
        available=not any(
            word in reason for reason in reasons
            for word in ("样本不足", "不可用", "上限")
        ),
        atr_pct=float(current_atr_pct),
        atr_pct_p20=_pct(atr_pct, 20, math.nan),
        atr_pct_p50=_pct(atr_pct, 50, math.nan),
        atr_pct_p80=_pct(atr_pct, 80, math.nan),
        range_pct_p50=_pct(range_pct, 50, math.nan),
        range_pct_p90=_pct(range_pct, 90, math.nan),
        gap_abs_pct_p50=_pct(gap_abs_pct, 50, math.nan),
        gap_abs_pct_p90=_pct(gap_abs_pct, 90, math.nan),
        close_position_p50=_pct(close_position, 50, 0.5),
        close_position_p90=_pct(close_position, 90, 0.9),
        ret5_abs_pct_p90=_pct(ret5_abs_pct, 90, 8.0),
        up_streak_p90=_pct(up_streak, 90, 3.0),
        realized_vol_p25=_pct(realized_vol, 25, math.nan),
        realized_vol_p75=_pct(realized_vol, 75, math.nan),
        realized_vol_now=float(realized_vol[-1]) if np.isfinite(realized_vol[-1]) else math.nan,
        max_drawdown_pct=max_drawdown,
        limit_touch_rate=float(np.nanmean(limit_touch)) if np.isfinite(limit_touch).any() else 0.0,
        reasons=reasons,
    )


def per_symbol_thresholds(
    baseline: SymbolBaseline,
    config: Optional[BaselineConfig] = None,
) -> SymbolThresholds:
    """把个股基准转成入场/止损/止盈阈值。

    核心逻辑：波动大的股票自动放宽止损、缩小仓位；波动小的股票收紧止损，
    而不是给所有股票同一个百分比。所有数值都绑定到该股自己的分位数。
    """
    cfg = config or BaselineConfig()
    if not baseline.available:
        # 不可用基准返回「永远拒绝」的阈值，绝不退化成通用参数。
        return SymbolThresholds(
            min_strength_score=100.0, atr_pct_floor=math.inf,
            atr_pct_ceiling=-math.inf, stop_pct=math.inf,
            take_profit_pct=math.inf, breakeven_after_r=1.0,
            max_close_position=-math.inf, max_gap_pct=-math.inf,
            max_ret5_pct=-math.inf, max_extension_atr=0.0,
            max_hold_days=0, cooldown_days=99,
        )

    def valid(value: float, fallback: float) -> float:
        return float(value) if np.isfinite(value) else float(fallback)

    atr_pct = valid(baseline.atr_pct, baseline.atr_pct_p50)
    atr_p20 = valid(baseline.atr_pct_p20, atr_pct * 0.7)
    atr_p80 = valid(baseline.atr_pct_p80, atr_pct * 1.4)
    atr_floor = max(cfg.min_atr_pct, atr_p20 * 0.65)
    atr_ceiling = min(cfg.hard_atr_cap_pct, max(atr_p80 * 1.30, atr_floor * 1.5))

    # 止损：1.5 倍该股当前 ATR%，并夹在自身 p20~p80 的两倍之间。
    stop_pct = _clamp(1.5 * atr_pct, max(0.8, 2.0 * atr_p20), max(1.2, 2.0 * atr_p80))
    ret5_p90 = valid(baseline.ret5_abs_pct_p90, max(6.0, atr_pct * 3.0))
    # 止盈：至少 2R，但不超过该股自身 5 日波动 p90，避免在窄幅股上挂不可达目标。
    take_profit_pct = _clamp(2.2 * stop_pct, 2.0 * stop_pct, max(2.05 * stop_pct, ret5_p90))

    vol_now = valid(baseline.realized_vol_now, 30.0)
    vol_p75 = valid(baseline.realized_vol_p75, vol_now * 1.2)
    hot_regime = vol_now > vol_p75
    streak_cap = max(2.0, valid(baseline.up_streak_p90, 3.0))
    min_score = _clamp(62.0 + (4.0 if hot_regime else 0.0) + (2.0 if streak_cap >= 5 else 0.0), 55.0, 72.0)

    return SymbolThresholds(
        min_strength_score=round(min_score, 2),
        atr_pct_floor=round(atr_floor, 3),
        atr_pct_ceiling=round(atr_ceiling, 3),
        stop_pct=round(stop_pct, 3),
        take_profit_pct=round(take_profit_pct, 3),
        breakeven_after_r=1.0,
        max_close_position=round(_clamp(valid(baseline.close_position_p90, 0.9) + 0.03, 0.65, 0.95), 3),
        max_gap_pct=round(max(1.5, valid(baseline.gap_abs_pct_p90, 2.0) * 1.10), 3),
        max_ret5_pct=round(max(4.0, ret5_p90 * 1.10), 3),
        max_extension_atr=round(_clamp(1.0 - 0.15 * (1.0 if hot_regime else 0.0), 0.7, 1.2), 3),
        max_hold_days=5 if atr_pct < 4.0 else 3,
        cooldown_days=1 if atr_pct < 4.0 else 2,
    )


def baseline_report(baseline: SymbolBaseline, thresholds: SymbolThresholds) -> Dict[str, Any]:
    """汇总成可落盘/可展示的结构。"""
    return {
        "code": baseline.code,
        "as_of": baseline.as_of,
        "samples": baseline.samples,
        "available": baseline.available,
        "baseline": baseline.to_dict(),
        "thresholds": thresholds.to_dict(),
    }
