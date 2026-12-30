# -*- coding: utf-8 -*-
"""DataFrame 列数组直取（扫描/预测热路径共用）。

``df[col]`` 每次都要走 BlockManager 取块并构造 Series（帧内存在 Arrow 字符串列时
还要过 Arrow 索引，单列 ~15-25µs，还会触发 ``Series.__finalize__``）；热路径只读
数值/日期列，直接按 ``df._mgr.blocks`` 拆出一维视图即可零拷贝拿到同一份数据。

- 数值块（kind in "biuf"）与日期块（"M"）：按 ``mgr_locs`` 拆列，返回 1D 视图；
- 复数块或扩展数组块（ndim != 2）：整体返回 None，调用方回退 pandas 路径。
"""
from typing import Dict, Optional

import numpy as np
import pandas as pd


def column_views(df: pd.DataFrame) -> Optional[Dict[str, np.ndarray]]:
    """返回 ``{列名: 一维列视图}``；布局不受支持时返回 None（调用方走 pandas 回退）。"""
    try:
        blocks = df._mgr.blocks
    except Exception:  # noqa: BLE001 - 拿不到块就走 pandas 回退
        return None
    out: Dict[str, np.ndarray] = {}
    # 列名一次转 list（~5µs），避免逐列 Index[pos]（Arrow 索引单次 ~2µs × 数十列）
    names = df.columns.tolist()
    for block in blocks:
        kind = block.dtype.kind
        if kind not in "biufM":
            if kind == "c":
                return None
            continue
        values = block.values
        if getattr(values, "ndim", None) != 2:
            return None
        for j, pos in enumerate(block.mgr_locs.as_array):
            out[names[pos]] = values[j]
    return out


def float_column(df: pd.DataFrame, views: Optional[Dict[str, np.ndarray]], name: str) -> np.ndarray:
    """单列 float64 数组：优先块视图（float64 零拷贝），否则回退 ``df[name].to_numpy(dtype=float)``。"""
    values = views.get(name) if views is not None else None
    if values is not None and values.dtype.kind in "biuf":
        return np.asarray(values, dtype=np.float64)
    return df[name].to_numpy(dtype=float)
