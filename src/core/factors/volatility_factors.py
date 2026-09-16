# -*- coding: utf-8 -*-
"""
=========================================================
波动率因子提供者 (Volatility Factor Provider)
=========================================================

计算：
1. ATR（真实波幅）及波动率百分比（ATR Pct）
2. 布林带带宽（Bandwidth）与 %B
3. 布林带挤压状态（Bollinger Squeeze，预示低波即将变盘爆发）
4. 肯特纳通道（Keltner Channel）位置
"""

import logging
from typing import Any, Dict, Tuple
import pandas as pd
from src.core.factors.base import BaseFactorProvider
from src.utils.indicators import atr

logger = logging.getLogger(__name__)


class VolatilityFactorProvider(BaseFactorProvider):
    """波动率类多维因子计算。"""

    name: str = "volatility_factors"
    category: str = "volatility"
    display_name: str = "波动率因子"
    description: str = "ATR 与波动率百分比、布林带宽与 %B、布林挤压、肯特纳通道位置"
    required_fields: Tuple[str, ...] = ("close", "high", "low")
    lookback_days: int = 20

    def compute(self, df: pd.DataFrame, **kwargs: Any) -> Dict[str, Any]:
        if df is None or len(df) < 20:
            return {"available": False, "error": "Insufficient data for volatility factors"}

        close = df["close"].astype(float)
        high = df["high"].astype(float)
        low = df["low"].astype(float)

        c_val = float(close.iloc[-1])

        # 1. ATR 14（Wilder 口径，见 src.utils.indicators.atr）
        atr14 = float(atr(high, low, close, 14).iloc[-1])
        atr_pct = (atr14 / c_val * 100.0) if c_val > 0 else 0.0

        # 2. 布林带 20, 2
        ma20 = close.rolling(20).mean()
        std20 = close.rolling(20).std()
        boll_upper = ma20 + 2.0 * std20
        boll_lower = ma20 - 2.0 * std20

        up_val = float(boll_upper.iloc[-1])
        low_val = float(boll_lower.iloc[-1])
        mid_val = float(ma20.iloc[-1])

        bandwidth = (up_val - low_val) / mid_val * 100.0 if mid_val > 0 else 0.0
        pct_b = (c_val - low_val) / (up_val - low_val) if (up_val - low_val) > 0 else 0.5

        # 3. 肯特纳通道 (EMA 20 + 1.5 * ATR 10)
        ema20 = close.ewm(span=20, adjust=False).mean()
        atr10 = atr(high, low, close, 10)
        keltner_upper = ema20 + 1.5 * atr10
        keltner_lower = ema20 - 1.5 * atr10

        # 4. 布林带挤压 Squeeze 判定：当布林带上下轨完全收缩进肯特纳通道内部时触发 Squeeze
        is_squeeze = bool(
            up_val < float(keltner_upper.iloc[-1]) and low_val > float(keltner_lower.iloc[-1])
        )

        return {
            "available": True,
            "atr14": round(atr14, 2),
            "atr_pct": round(atr_pct, 2),
            "boll_upper": round(up_val, 2),
            "boll_mid": round(mid_val, 2),
            "boll_lower": round(low_val, 2),
            "boll_bandwidth": round(bandwidth, 2),
            "boll_pct_b": round(pct_b, 3),
            "is_bollinger_squeeze": is_squeeze,
            "squeeze_state_cn": "处于低波变盘临界点(Squeeze)" if is_squeeze else "正常波动扩张",
        }
