"""Kronos 原始采样输出的 OHLC 物理约束测试。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.services.kronos.ohlc_guard import _enforce_price_ohlc, _enforce_sample_ohlc


def test_enforce_price_ohlc_repairs_high_low_without_moving_open_close() -> None:
    frame = pd.DataFrame(
        {
            "open": [10.0],
            "high": [9.8],
            "low": [10.2],
            "close": [10.1],
            "volume": [100.0],
        }
    )

    fixed = _enforce_price_ohlc(frame)

    assert fixed["open"].iloc[0] == 10.0
    assert fixed["close"].iloc[0] == 10.1
    assert fixed["high"].iloc[0] >= 10.1
    assert fixed["low"].iloc[0] <= 10.0


def test_enforce_sample_ohlc_repairs_each_sample_path() -> None:
    samples = np.zeros((2, 2, 6), dtype=float)
    samples[:, :, 0] = 10.0
    samples[:, :, 1] = 9.5
    samples[:, :, 2] = 10.5
    samples[:, :, 3] = 10.2

    fixed = _enforce_sample_ohlc(samples)

    assert np.all(fixed[:, :, 1] >= np.maximum(fixed[:, :, 0], fixed[:, :, 3]))
    assert np.all(fixed[:, :, 2] <= np.minimum(fixed[:, :, 0], fixed[:, :, 3]))
    assert np.all(fixed[:, :, 2] > 0)
