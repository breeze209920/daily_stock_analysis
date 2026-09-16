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

        # 1. OBV 计算
        direction = np.sign(close.diff().fillna(0))
        obv = (direction * volume).cumsum()
        obv_ma10 = obv.rolling(10).mean()
        obv_bullish = bool(obv.iloc[-1] > obv_ma10.iloc[-1]) if len(obv) >= 10 else True

        # 2. VWAP 计算（日内/滚动窗口）
        typical_price = (high + low + close) / 3.0
        rolling_tp_vol = (typical_price * volume).rolling(20).sum()
        rolling_vol = volume.rolling(20).sum()
        vwap_series = rolling_tp_vol / rolling_vol
        vwap_val = float(vwap_series.iloc[-1]) if not pd.isna(vwap_series.iloc[-1]) else c_val
        vwap_bias_pct = (c_val - vwap_val) / vwap_val * 100.0 if vwap_val > 0 else 0.0

        # 3. MFI (Money Flow Index, 14 周期)
        mfi_val = self._compute_mfi(typical_price, volume, period=14)

        # 4. 量比与均量
        vol_ma5 = volume.rolling(5).mean()
        vol_ma20 = volume.rolling(20).mean()
        vol_val = float(volume.iloc[-1])
        vol_ma5_val = float(vol_ma5.iloc[-1]) if not pd.isna(vol_ma5.iloc[-1]) else vol_val
        vol_ma20_val = float(vol_ma20.iloc[-1]) if not pd.isna(vol_ma20.iloc[-1]) else vol_val

        vol_ratio_5d = (vol_val / vol_ma5_val) if vol_ma5_val > 0 else 1.0
        vol_ratio_20d = (vol_val / vol_ma20_val) if vol_ma20_val > 0 else 1.0

        return {
            "available": True,
            "obv": float(obv.iloc[-1]),
            "obv_ma10": float(obv_ma10.iloc[-1]) if not pd.isna(obv_ma10.iloc[-1]) else float(obv.iloc[-1]),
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
    def _compute_mfi(typical_price: pd.Series, volume: pd.Series, period: int = 14) -> float:
        """计算 Money Flow Index (0-100)。"""
        if len(typical_price) < period + 2:
            return 50.0

        raw_money_flow = typical_price * volume
        pos_flow = pd.Series(0.0, index=typical_price.index)
        neg_flow = pd.Series(0.0, index=typical_price.index)

        diff = typical_price.diff()
        pos_flow[diff > 0] = raw_money_flow[diff > 0]
        neg_flow[diff < 0] = raw_money_flow[diff < 0]

        pos_sum = pos_flow.rolling(period).sum().iloc[-1]
        neg_sum = neg_flow.rolling(period).sum().iloc[-1]

        if neg_sum <= 0:
            return 100.0 if pos_sum > 0 else 50.0
        mr = pos_sum / neg_sum
        mfi = 100.0 - (100.0 / (1.0 + mr))
        return float(np.clip(mfi, 0.0, 100.0))
