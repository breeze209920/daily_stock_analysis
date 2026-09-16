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
from src.utils.indicators import atr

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

        # 1. 均线与斜率
        ma5 = close.rolling(5).mean()
        ma10 = close.rolling(10).mean()
        ma20 = close.rolling(20).mean()
        ma60 = close.rolling(60).mean() if len(close) >= 60 else pd.Series(np.nan, index=close.index)

        c_val = float(close.iloc[-1])
        ma5_val = float(ma5.iloc[-1]) if not pd.isna(ma5.iloc[-1]) else c_val
        ma10_val = float(ma10.iloc[-1]) if not pd.isna(ma10.iloc[-1]) else c_val
        ma20_val = float(ma20.iloc[-1]) if not pd.isna(ma20.iloc[-1]) else c_val
        ma60_val = float(ma60.iloc[-1]) if not pd.isna(ma60.iloc[-1]) else 0.0

        # 斜率计算（最近3根变化率）
        slope5 = (ma5.iloc[-1] - ma5.iloc[-3]) / 3.0 if len(ma5) >= 3 and not pd.isna(ma5.iloc[-3]) else 0.0
        slope10 = (ma10.iloc[-1] - ma10.iloc[-3]) / 3.0 if len(ma10) >= 3 and not pd.isna(ma10.iloc[-3]) else 0.0
        slope20 = (ma20.iloc[-1] - ma20.iloc[-3]) / 3.0 if len(ma20) >= 3 and not pd.isna(ma20.iloc[-3]) else 0.0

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
            ma_dpo = close.rolling(20).mean()
            # DPO = Close - Shifted MA(20, (20/2)+1)
            shift_len = int(20 / 2 + 1)
            if len(ma_dpo) > shift_len and not pd.isna(ma_dpo.iloc[-shift_len]):
                dpo_val = round(float(c_val - ma_dpo.iloc[-shift_len]), 3)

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
        """计算 SuperTrend 方向与通道轨。"""
        if len(close) < period + 2:
            return "neutral", float(close.iloc[-1])

        # ATR（Wilder 口径，见 src.utils.indicators.atr）
        atr_series = atr(high, low, close, period)

        hl2 = (high + low) / 2.0
        upper_band = hl2 + multiplier * atr_series
        lower_band = hl2 - multiplier * atr_series

        direction = "bullish"
        st_line = lower_band.iloc[-1]

        last_c = close.iloc[-1]
        last_up = upper_band.iloc[-1]
        last_low = lower_band.iloc[-1]

        if not pd.isna(last_up) and not pd.isna(last_low):
            if last_c < last_low:
                direction = "bearish"
                st_line = last_up
            else:
                direction = "bullish"
                st_line = last_low

        return direction, float(st_line) if not pd.isna(st_line) else float(last_c)
