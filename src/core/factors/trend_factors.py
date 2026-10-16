# -*- coding: utf-8 -*-
"""
=========================================================
趋势因子提供者 (Trend Factor Provider)
=========================================================

计算：
1. MA5/10/20/60 多头/空头排列度量与排列状态
2. 各周期均线斜率（Slope 5/10/20）
3. SuperTrend（超级趋势线）方向与支撑/阻力价位
4. DPO（Detrended Price Oscillator）去趋势摆动指标
"""

import logging
from typing import Any, Dict, Tuple

import numpy as np
import pandas as pd

from src.core.factors.base import BaseFactorProvider

# ``atr`` 保留为 canonical 绑定：test_metric_convergence 断言
# ``trend_factors.atr is indicators.atr``（SuperTrend 不得自写一份）。
# 实际计算改由 src.utils.shared_indicators.shared_atr 委托同一条 canonical 路径。
from src.utils.indicators import atr, rolling_shift  # noqa: F401
from src.utils.shared_indicators import shared_atr, shared_rolling_mean

logger = logging.getLogger(__name__)


class TrendFactorProvider(BaseFactorProvider):
    """趋势类多维因子计算。"""

    name: str = "trend_factors"
    category: str = "trend"
    display_name: str = "趋势因子"
    description: str = "MA5/10/20/60 排列与斜率、SuperTrend 方向、DPO 去趋势摆动"
    required_fields: Tuple[str, ...] = ("close", "high", "low")
    lookback_days: int = 60

    def compute(self, df: pd.DataFrame, **kwargs: Any) -> Dict[str, Any]:
        if df is None or len(df) < 5:
            return {"available": False, "error": "Insufficient data for trend factors"}

        close = df["close"].astype(float)
        high = df["high"].astype(float)
        low = df["low"].astype(float)
        closes = close.to_numpy(dtype=float)

        # 1. 均线与斜率（numpy rolling，见 src.utils.indicators；经 shared_* 跨阶段复用）
        ma5 = shared_rolling_mean(closes, 5)
        ma10 = shared_rolling_mean(closes, 10)
        ma20 = shared_rolling_mean(closes, 20)
        ma60 = shared_rolling_mean(closes, 60) if closes.shape[0] >= 60 else np.full(closes.shape[0], np.nan)

        c_val = float(closes[-1])
        ma5_val = float(ma5[-1]) if not np.isnan(ma5[-1]) else c_val
        ma10_val = float(ma10[-1]) if not np.isnan(ma10[-1]) else c_val
        ma20_val = float(ma20[-1]) if not np.isnan(ma20[-1]) else c_val
        ma60_val = float(ma60[-1]) if not np.isnan(ma60[-1]) else 0.0

        # 斜率计算：取「近 3 个点 = 2 根跨度」的每根平均变化。
        # 旧实现除以 3.0 而跨度只有 2 根，斜率被系统性低估 1/3（应为 /2）。
        slope5 = (ma5[-1] - ma5[-3]) / 2.0 if len(ma5) >= 3 and not np.isnan(ma5[-3]) else 0.0
        slope10 = (ma10[-1] - ma10[-3]) / 2.0 if len(ma10) >= 3 and not np.isnan(ma10[-3]) else 0.0
        slope20 = (ma20[-1] - ma20[-3]) / 2.0 if len(ma20) >= 3 and not np.isnan(ma20[-3]) else 0.0

        # 均线排列判断
        if ma5_val > ma10_val > ma20_val > 0:
            ma_alignment = "bullish"
            ma_alignment_cn = "多头排列"
        elif 0 < ma5_val < ma10_val < ma20_val:
            ma_alignment = "bearish"
            ma_alignment_cn = "空头排列"
        else:
            ma_alignment = "consolidating"
            ma_alignment_cn = "交织震荡"

        # 2. SuperTrend（ATR 周期 10，乘数 3.0）
        st_dir, st_val = self._compute_supertrend(high, low, close, period=10, multiplier=3.0)

        # 3. DPO（20 周期）
        dpo_val = 0.0
        if len(close) >= 30:
            # DPO = Close - MA(20) 前移 (20/2 + 1) 根后的值，即 close[i] - SMA20[i - 11]。
            # 旧实现取 iloc[-11]（等价 i-10，差一根），DPO 系统性偏小/偏大一根的量级。
            shift_len = int(20 / 2 + 1)
            # ma20 上面已算过，直接复用（旧实现又算了一遍 rolling(20).mean()，120 行 ~150µs）
            ma_dpo_shifted_last = rolling_shift(ma20, shift_len)[-1]
            if not np.isnan(ma_dpo_shifted_last):
                dpo_val = round(float(c_val - ma_dpo_shifted_last), 3)

        return {
            "available": True,
            "ma5": round(ma5_val, 2),
            "ma10": round(ma10_val, 2),
            "ma20": round(ma20_val, 2),
            "ma60": round(ma60_val, 2) if ma60_val > 0 else None,
            "slope5": round(float(slope5), 4),
            "slope10": round(float(slope10), 4),
            "slope20": round(float(slope20), 4),
            "ma_alignment": ma_alignment,
            "ma_alignment_cn": ma_alignment_cn,
            "supertrend_direction": st_dir,  # 'bullish' / 'bearish'
            "supertrend_line": round(float(st_val), 2),
            "dpo": dpo_val,
        }

    @staticmethod
    def _compute_supertrend(
        high: pd.Series, low: pd.Series, close: pd.Series, period: int = 10, multiplier: float = 3.0
    ) -> tuple[str, float]:
        """计算 SuperTrend 方向与跟踪轨（标准口径：两条最终带逐根「只进不退」迭代）。

        旧实现只把原始 ``HL2 ∓ k·ATR`` 与最后一根收盘价比大小，缺少最终带的 ratcheting：
        上升段下轨不会抬升、下降段上轨不会下压，等于没有趋势记忆，方向会在同一带状区
        反复翻转，输出的也不是跟踪线。此处按通行的 SuperTrend 定义逐根迭代：

        - 最终上轨 ``final_upper[i] = min(upper_basic[i], final_upper[i-1])``（前一根收盘未站上上轨时）；
        - 最终下轨 ``final_lower[i] = max(lower_basic[i], final_lower[i-1])``（前一根收盘未跌破下轨时）；
        - 方向在收盘突破对侧最终带时翻转，否则沿用前一根方向；
        - 跟踪线取方向对应的最终带（多头取下轨、空头取上轨）。
        """
        if len(close) < period + 2:
            return "neutral", float(close.iloc[-1])

        # ATR（Wilder 口径，见 src.utils.indicators.atr；经 shared_atr 与
        # volatility_factors 的 ATR(10) 复用同一次计算）
        atr_series = shared_atr(high, low, close, period)

        h = np.asarray(high, dtype=float)
        lows = np.asarray(low, dtype=float)
        closes_arr = np.asarray(close, dtype=float)
        atr_arr = np.asarray(atr_series, dtype=float)
        hl2 = (h + lows) / 2.0
        upper_basic = hl2 + multiplier * atr_arr
        lower_basic = hl2 - multiplier * atr_arr

        # 逐根 ratcheting 本身是路径依赖、无法向量化，但循环体内每一步都只是标量比较。
        # 旧写法在 np.ndarray 上取标量（每步产生 np.float64 装箱 + 富比较），120 根实测
        # 1.15ms；改用 Python float 列表后同样语义、单步约 1/3 成本。
        ub = upper_basic.tolist()
        lb = lower_basic.tolist()
        cl = closes_arr.tolist()
        n = len(cl)

        # 首个 ATR 有效位次（NaN 自比较为真，避开 np.isnan 的逐次调用）
        start = 0
        while start < n and (ub[start] != ub[start] or lb[start] != lb[start]):
            start += 1
        if start >= n:
            return "neutral", float(closes_arr[-1])

        final_upper = [0.0] * n
        final_lower = [0.0] * n
        trend = [1] * n
        line = [0.0] * n

        fu = final_upper[start] = ub[start]
        fl = final_lower[start] = lb[start]
        line[start] = fl
        tr = trend[start] = 1

        for i in range(start + 1, n):
            prev_c = cl[i - 1]
            u = ub[i]
            lo = lb[i]
            # 必须用内建 min/max 而非条件表达式：NaN 时 min(a, NaN) 返回 NaN 而
            # min(NaN, a) 返回 a，顺序敏感；条件表达式会退化成一个恒不成立的分支。
            fu = min(u, fu) if prev_c <= fu else u
            fl = max(lo, fl) if prev_c >= fl else lo
            if tr == 1:
                tr = -1 if cl[i] < fl else 1
            else:
                tr = 1 if cl[i] > fu else -1
            final_upper[i] = fu
            final_lower[i] = fl
            trend[i] = tr
            line[i] = fl if tr == 1 else fu

        st_line = line[-1]
        direction = "bullish" if trend[-1] == 1 else "bearish"
        if st_line != st_line:
            return "neutral", float(closes_arr[-1])
        return direction, float(st_line)
