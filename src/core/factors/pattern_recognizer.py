# -*- coding: utf-8 -*-
"""
=========================================================
经典K线与量价形态识别引擎 (Pattern Recognizer)
=========================================================

识别：
1. 双底（W底）、双顶（M顶）结构与颈线突破判定
2. 经典 K 线组合：红三兵（Three White Soldiers）、三只乌鸦（Three Black Crows）
3. 吞没形态（Bullish / Bearish Engulfing）
4. 晨星 / 暮星（Morning Star / Evening Star）
5. 箱体整理与突破（Box Range & Breakout）
"""

import logging
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.core.factors.base import BaseFactorProvider

logger = logging.getLogger(__name__)


class PatternRecognizer(BaseFactorProvider):
    """经典K线与价格结构形态识别器。"""

    name: str = "pattern_recognizer"
    category: str = "pattern"
    display_name: str = "形态识别"
    description: str = "双底/双顶与颈线突破、红三兵/三只乌鸦、吞没、晨暮星、箱体突破"
    required_fields: Tuple[str, ...] = ("open", "high", "low", "close")
    lookback_days: int = 20

    def compute(self, df: pd.DataFrame, **kwargs: Any) -> Dict[str, Any]:
        if df is None or len(df) < 15:
            return {"available": False, "error": "Insufficient data for pattern recognition"}

        patterns_detected: List[str] = []
        pattern_bias = "neutral"
        pattern_bias_cn = "中性"
        key_level: Optional[float] = None

        close = df["close"].astype(float).to_numpy()
        open_p = df["open"].astype(float).to_numpy()
        high = df["high"].astype(float).to_numpy()
        low = df["low"].astype(float).to_numpy()

        n = len(close)

        # 1. 吞没形态 (Engulfing)
        if n >= 2:
            prev_body = abs(close[-2] - open_p[-2])
            curr_body = abs(close[-1] - open_p[-1])
            if close[-2] < open_p[-2] and close[-1] > open_p[-1]:  # 前阴后阳
                if open_p[-1] <= close[-2] and close[-1] >= open_p[-2] and curr_body > prev_body * 1.1:
                    patterns_detected.append("看涨吞没 (Bullish Engulfing)")
                    pattern_bias = "bullish"
                    pattern_bias_cn = "看涨"
            elif close[-2] > open_p[-2] and close[-1] < open_p[-1]:  # 前阳后阴
                if open_p[-1] >= close[-2] and close[-1] <= open_p[-2] and curr_body > prev_body * 1.1:
                    patterns_detected.append("看跌吞没 (Bearish Engulfing)")
                    pattern_bias = "bearish"
                    pattern_bias_cn = "看跌"

        # 2. 红三兵 (Three White Soldiers) / 三只乌鸦 (Three Black Crows)
        if n >= 3:
            c1, c2, c3 = close[-3], close[-2], close[-1]
            o1, o2, o3 = open_p[-3], open_p[-2], open_p[-1]
            if (c1 > o1) and (c2 > o2) and (c3 > o3) and (c3 > c2 > c1) and (o3 > o2 > o1):
                patterns_detected.append("红三兵 (Three White Soldiers)")
                pattern_bias = "bullish"
                pattern_bias_cn = "强烈看涨"
            elif (c1 < o1) and (c2 < o2) and (c3 < o3) and (c3 < c2 < c1) and (o3 < o2 < o1):
                patterns_detected.append("三只乌鸦 (Three Black Crows)")
                pattern_bias = "bearish"
                pattern_bias_cn = "强烈看跌"

        # 3. 早晨之星 / 黄昏之星 (Morning / Evening Star)
        if n >= 3:
            body1 = abs(close[-3] - open_p[-3])
            body2 = abs(close[-2] - open_p[-2])
            # 早晨之星：大阴线 + 底部小十字星/小实体 + 实体反包阳线
            if close[-3] < open_p[-3] and body2 < body1 * 0.4 and close[-1] > open_p[-1] and close[-1] > (open_p[-3] + close[-3]) / 2.0:
                patterns_detected.append("早晨之星 (Morning Star)")
                pattern_bias = "bullish"
                pattern_bias_cn = "看涨反转"
            # 黄昏之星：大阳线 + 顶部小实体 + 实体深跌阴线
            elif close[-3] > open_p[-3] and body2 < body1 * 0.4 and close[-1] < open_p[-1] and close[-1] < (open_p[-3] + close[-3]) / 2.0:
                patterns_detected.append("黄昏之星 (Evening Star)")
                pattern_bias = "bearish"
                pattern_bias_cn = "看跌反转"

        # 4. 双底 (W底) / 双顶 (M顶) 结构检测（近 30 根 K 线）
        if n >= 30:
            window_low = low[-30:]
            window_high = high[-30:]
            min1_idx = int(np.argmin(window_low[:15]))
            min2_idx = 15 + int(np.argmin(window_low[15:]))
            min1 = window_low[min1_idx]
            min2 = window_low[min2_idx]

            # 两个低点价位相差在 3% 以内，且中间有明显颈线高点
            if abs(min1 - min2) / min1 < 0.03:
                neckline_high = float(np.max(window_high[min1_idx:min2_idx]))
                if close[-1] >= neckline_high * 0.99:
                    patterns_detected.append("双底突破 (Double Bottom / W-Bottom)")
                    pattern_bias = "bullish"
                    pattern_bias_cn = "看涨突破"
                    key_level = round(neckline_high, 2)

            # 双顶检测
            max1_idx = int(np.argmax(window_high[:15]))
            max2_idx = 15 + int(np.argmax(window_high[15:]))
            max1 = window_high[max1_idx]
            max2 = window_high[max2_idx]
            if abs(max1 - max2) / max1 < 0.03:
                neckline_low = float(np.min(window_low[max1_idx:max2_idx]))
                if close[-1] <= neckline_low * 1.01:
                    patterns_detected.append("双顶破位 (Double Top / M-Top)")
                    pattern_bias = "bearish"
                    pattern_bias_cn = "看跌破位"
                    key_level = round(neckline_low, 2)

        # 5. 箱体整理与突破 (Box Consolidation & Breakout)
        if n >= 20:
            box_high = float(np.max(high[-20:-1]))
            box_low = float(np.min(low[-20:-1]))
            box_height_pct = (box_high - box_low) / box_low * 100.0 if box_low > 0 else 0.0

            if 3.0 <= box_height_pct <= 12.0:  # 振幅收敛在 3%-12% 之间构成箱体
                if close[-1] > box_high:
                    patterns_detected.append(f"箱体向上突破 (Box Breakout > {box_high:.2f})")
                    pattern_bias = "bullish"
                    pattern_bias_cn = "箱体突破看涨"
                    key_level = round(box_high, 2)
                elif close[-1] < box_low:
                    patterns_detected.append(f"箱体向下破位 (Box Breakdown < {box_low:.2f})")
                    pattern_bias = "bearish"
                    pattern_bias_cn = "箱体破位看跌"
                    key_level = round(box_low, 2)

        if not patterns_detected:
            patterns_detected.append("常规K线波动")

        return {
            "available": True,
            "patterns": patterns_detected,
            "primary_pattern": patterns_detected[0],
            "pattern_bias": pattern_bias,
            "pattern_bias_cn": pattern_bias_cn,
            "key_neckline_or_box_level": key_level,
        }
