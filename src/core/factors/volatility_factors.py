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
from src.utils.indicators import _ewma_adjust_false
# canonical ATR 绑定：test_metric_convergence 的 test_atr_sites_delegate_to_the_canonical_helper
# 断言本模块的 ``atr`` 必须是 indicators.atr；实际计算已改走 shared_atr（同一条 canonical 路径）。
from src.utils.indicators import atr  # noqa: F401
from src.utils.shared_indicators import shared_atr, shared_rolling_mean, shared_rolling_std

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
        # 经 shared_atr：与 stock_analyzer / kline_predictor / grid_strategy 的 ATR(14)
        # 同源同参，整条链路只算一次
        atr14 = float(shared_atr(high, low, close, 14)[-1])
        atr_pct = (atr14 / c_val * 100.0) if c_val > 0 else 0.0

        # 2. 布林带 20, 2（numpy rolling，见 src.utils.indicators）
        # std 取总体标准差 ddof=0（布林带定义 / 行情软件 / TA-Lib 口径）；
        # pandas 默认 ddof=1 会让带宽偏宽 ≈2.6%（sqrt(20/19)），连带 %B 与挤压判定偏移。
        # ma20 / std20 与 kline_predictor 的同参计算一致，经 shared_* 复用。
        closes = close.to_numpy(dtype=float)
        ma20 = shared_rolling_mean(closes, 20)
        std20 = shared_rolling_std(closes, 20, ddof=0)

        mid_val = float(ma20[-1])
        up_val = float(ma20[-1] + 2.0 * std20[-1])
        low_val = float(ma20[-1] - 2.0 * std20[-1])

        bandwidth = (up_val - low_val) / mid_val * 100.0 if mid_val > 0 else 0.0
        pct_b = (c_val - low_val) / (up_val - low_val) if (up_val - low_val) > 0 else 0.5

        # 3. 肯特纳通道 (EMA 20 + 1.5 * ATR 10)
        # 上下轨只有最后一根被读到，故直接就散值算：省掉 ema20 / atr10 / 上下轨 4 个 Series
        # 的构造。ewm(span=20, adjust=False) 的 alpha = 2/(20+1)。
        ema20_last = float(_ewma_adjust_false(closes, 2.0 / 21.0)[-1])
        atr10_last = float(shared_atr(high, low, close, 10)[-1])

        # 4. 布林带挤压 Squeeze 判定：当布林带上下轨完全收缩进肯特纳通道内部时触发 Squeeze
        is_squeeze = bool(
            up_val < ema20_last + 1.5 * atr10_last and low_val > ema20_last - 1.5 * atr10_last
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
