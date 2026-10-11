# -*- coding: utf-8 -*-
"""Kronos 采样输出的 OHLC 物理约束（纯 numpy，不依赖 torch）。

刻意放在 ``model`` 包之外：``src/services/kronos/model/__init__.py`` 会拉起 torch，
而这两个函数只做 high/low 包络修复。独立成模块后，未安装 torch 的环境也能导入并单测，
与仓库「Kronos 辅助逻辑不强制 torch」的既有约定保持一致。
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _enforce_price_ohlc(frame: pd.DataFrame, price_cols: tuple[str, ...] = ("open", "high", "low", "close")) -> pd.DataFrame:
    """维持单根 K 线的物理约束，不改变 open/close 的水平。"""
    if not isinstance(frame, pd.DataFrame) or not all(col in frame.columns for col in price_cols):
        return frame
    result = frame.copy()
    open_v = result["open"]
    close_v = result["close"]
    result["high"] = np.maximum(result["high"], np.maximum(open_v, close_v))
    result["low"] = np.maximum(
        np.minimum(result["low"], np.minimum(open_v, close_v)),
        1e-6,
    )
    return result


def _enforce_sample_ohlc(samples: np.ndarray) -> np.ndarray:
    """对 (sample, time, feature) 的采样矩阵逐根修复 high/low 包络。"""
    if not isinstance(samples, np.ndarray) or samples.ndim != 3 or samples.shape[2] < 4:
        return samples
    result = samples.copy()
    open_v = result[:, :, 0]
    close_v = result[:, :, 3]
    result[:, :, 1] = np.maximum(result[:, :, 1], np.maximum(open_v, close_v))
    result[:, :, 2] = np.maximum(
        np.minimum(result[:, :, 2], np.minimum(open_v, close_v)),
        1e-6,
    )
    return result
