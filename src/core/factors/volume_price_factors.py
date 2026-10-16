# -*- coding: utf-8 -*-
"""
=========================================================
量价与资金流向因子提供者 (Volume Price Factor Provider)
=========================================================

计算：
1. OBV（On-Balance Volume）能量潮与 OBV-MA10 交叉
2. VWAP（成交量加权平均价）及现价对 VWAP 偏离度
3. MFI（Money Flow Index）资金流量指标（0-100，超买/超卖与背离）
4. 量比与 5 日/20 日成交量均线比率
"""

import logging
from typing import Any, Dict, Tuple

import numpy as np
import pandas as pd

from src.core.factors.base import BaseFactorProvider
from src.utils.indicators import rolling_mean, rolling_sum

logger = logging.getLogger(__name__)


class VolumePriceFactorProvider(BaseFactorProvider):
    """量价与资金流向因子计算。"""

    name: str = "volume_price_factors"
    category: str = "volume_price"
    display_name: str = "量价资金因子"
    description: str = "OBV 与均线交叉、VWAP 偏离度、MFI 资金流量、量比与量均比率"
    required_fields: Tuple[str, ...] = ("close", "high", "low", "volume")
    lookback_days: int = 20

    def compute(self, df: pd.DataFrame, **kwargs: Any) -> Dict[str, Any]:
        if df is None or len(df) < 10:
            return {"available": False, "error": "Insufficient data for volume price factors"}

        close = df["close"].astype(float)
        high = df["high"].astype(float)
        low = df["low"].astype(float)
        volume = df["volume"].astype(float)

        c_val = float(close.iloc[-1])
        close_arr = close.to_numpy(dtype=float)
        vol_arr = volume.to_numpy(dtype=float)
        tp_arr = (high.to_numpy(dtype=float) + low.to_numpy(dtype=float) + close_arr) / 3.0

        # 1. OBV 计算
        # direction 由 numpy 差分+sign 直接得到（首根取 0，等价 diff().fillna(0)）；
        # 旧实现要建 4 个中间 Series（diff / fillna / sign / 乘积）再 cumsum。
        direction = np.empty(close_arr.shape[0], dtype=float)
        direction[0] = 0.0
        direction[1:] = np.sign(close_arr[1:] - close_arr[:-1])
        obv = np.cumsum(direction * vol_arr)
        obv_ma10 = rolling_mean(obv, 10)
        obv_bullish = bool(obv[-1] > obv_ma10[-1]) if obv.shape[0] >= 10 else True

        # 2. VWAP 计算（滚动 20 日窗口）
        rolling_tp_vol = rolling_sum(tp_arr * vol_arr, 20)
        rolling_vol = rolling_sum(vol_arr, 20)
        with np.errstate(divide="ignore", invalid="ignore"):
            vwap_last = (rolling_tp_vol / rolling_vol)[-1]
        vwap_val = float(vwap_last) if vwap_last == vwap_last else c_val
        vwap_bias_pct = (c_val - vwap_val) / vwap_val * 100.0 if vwap_val > 0 else 0.0

        # 3. MFI (Money Flow Index, 14 周期)
        mfi_val = self._compute_mfi(tp_arr, vol_arr, period=14)

        # 4. 量比与均量
        vol_ma5 = rolling_mean(vol_arr, 5)
        vol_ma20 = rolling_mean(vol_arr, 20)
        vol_val = float(vol_arr[-1])
        vol_ma5_val = float(vol_ma5[-1]) if not np.isnan(vol_ma5[-1]) else vol_val
        vol_ma20_val = float(vol_ma20[-1]) if not np.isnan(vol_ma20[-1]) else vol_val

        vol_ratio_5d = (vol_val / vol_ma5_val) if vol_ma5_val > 0 else 1.0
        vol_ratio_20d = (vol_val / vol_ma20_val) if vol_ma20_val > 0 else 1.0

        return {
            "available": True,
            "obv": float(obv[-1]),
            "obv_ma10": float(obv_ma10[-1]) if not np.isnan(obv_ma10[-1]) else float(obv[-1]),
            "is_obv_bullish": obv_bullish,
            "obv_trend_cn": "能量潮向上突破均线" if obv_bullish else "能量潮跌破均线走弱",
            "vwap": round(vwap_val, 2),
            "vwap_bias_pct": round(vwap_bias_pct, 2),
            "mfi": round(mfi_val, 1),
            "mfi_status_cn": "资金超买" if mfi_val > 80 else ("资金超卖" if mfi_val < 20 else "资金流向正常"),
            "volume_ratio_5d": round(vol_ratio_5d, 2),
            "volume_ratio_20d": round(vol_ratio_20d, 2),
        }

    @staticmethod
    def _compute_mfi(typical_price, volume, period: int = 14) -> float:
        """计算 Money Flow Index (0-100)。入参可为 Series 或 ndarray。"""
        n = len(typical_price)
        if n < period + 2:
            return 50.0

        # 正/负资金流用 numpy 掩码直接构造：旧实现要建 2 个全 0 Series + 1 个 diff Series
        # + 2 个布尔掩码 + 2 次布尔索引赋值。窗口求和走 numpy rolling_sum。
        tp = np.asarray(typical_price, dtype=float)
        vol = np.asarray(volume, dtype=float)
        raw_money_flow = tp * vol
        diff = np.empty(n, dtype=float)
        diff[0] = np.nan          # 与 Series.diff() 首根为 NaN 一致 → 两处条件均不成立
        diff[1:] = tp[1:] - tp[:-1]

        pos_flow = np.where(diff > 0, raw_money_flow, 0.0)
        neg_flow = np.where(diff < 0, raw_money_flow, 0.0)

        pos_sum = rolling_sum(pos_flow, period)[-1]
        neg_sum = rolling_sum(neg_flow, period)[-1]

        if neg_sum <= 0:
            return 100.0 if pos_sum > 0 else 50.0
        mr = pos_sum / neg_sum
        mfi = 100.0 - (100.0 / (1.0 + mr))
        return float(np.clip(mfi, 0.0, 100.0))
