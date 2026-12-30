# -*- coding: utf-8 -*-
"""跨阶段共享指标（按输入内容记忆化的薄层）。

背景
────
同一标的的日线，在一条链路里会被多个**相互独立**的入口各算一遍相同指标：

- ``StockTrendAnalyzer.analyze``（MA5/10/20/60、MACD、RSI、ATR）
- ``TrendFactorProvider.compute``（MA5/10/20/60、SuperTrend 的 ATR(10)、DPO）
- ``VolatilityFactorProvider.compute``（ATR(14)、ATR(10)、布林带 MA20/σ）
- ``KLinePredictor.evaluate_signal``（MA、布林带、ATR(14)、MACD、KDJ、量能）

生产调用方全部是「各自传入原始 df」的形态（**没有任何帧穿透**，见
``market_review_service`` / ``batch_engine_scheduler``），
因此这里用**按输入数组内容记忆化**来消除重复，而不是改各入口的签名、或要求调用方
预算并透传一个指标帧——后者会把改动扩散到所有调用方，且基准脚本与生产链路将各测一套。

实测可省：ATR14 省 3 次 0.70ms、MACD 省 1 次 0.39ms、MA5/10/20 省 6 次 0.38ms、
布林带 σ 省 1 次 0.20ms，合计约 1.85ms/标的（单标的链路 ~14ms 的 13%）。

安全性
──────
cache key 是**输入数组的字节摘要**（blake2b-128）。命中 ⇒ 输入逐位相同 ⇒ 结果必然相同，
即标准纯函数记忆化：**命中永远不会给出错误值**，最坏情况只是 key 不同导致 miss。
这正是它能够安全跨模块共享的原因——不需要任何失效逻辑，也不存在「数据变了缓存没更新」。
（浮点 ``-0.0``/``0.0`` 与不同 NaN 载荷会产生不同 key，但这只会造成 miss，不会算错。）

返回值是 ndarray（不是 Series），调用方**不得原地修改**——本仓所有消费方均为只读
（写入前都会先构造新数组，见各 provider 与 ``_compute_indicators``）。

口径
──────
本模块只做记忆化，**不改变任何公式**：内部一律委托 ``src/utils/indicators.py`` 的
canonical 实现。参数（window / min_periods / ddof / period）都进 cache key，
所以 ``min_periods=None`` 与 ``min_periods=window`` 会归一化为同一个 key（二者在
``rolling_mean`` 内部本就等价），而 MA60 的 ``min_periods=20``（kline_predictor）与
``min_periods=None``（stock_analyzer / trend_factors）是**两个不同的 key**，
各自的 ramp-up 语义原样保留，不会被悄悄合并。

开关
──────
环境变量 ``DSA_SHARED_INDICATORS=0``（或 :func:`set_enabled`) 可关闭本层：
关闭后每次现算、且不计算摘要，用于 A/B 对比与回滚（行为与接入前逐位一致）。
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
from collections import OrderedDict
from typing import Any, Dict, Optional, Tuple

import numpy as np

from src.utils.indicators import (
    atr_array,
    kdj_arrays,
    macd_arrays,
    rolling_mean,
    rolling_std,
    wilder_rsi_array,
)

logger = logging.getLogger(__name__)

# 容量：一条链路里每个标的会产生 mean(5/10/20/60 各自)、std、atr、macd 若干条记录，
# 16 worker 并发时约 6-10 条/标的。256 足以让「同一标的的各阶段」全部命中而不互相挤出；
# 输出数组约 1-3KB/条，最坏 ~1MB 内存。
_MAX_ENTRIES = 256

_ENABLED = os.getenv("DSA_SHARED_INDICATORS", "1").strip().lower() not in ("0", "false", "no", "off")

_cache: "OrderedDict[Any, Any]" = OrderedDict()
_lock = threading.Lock()
_hits = 0
_misses = 0
_evictions = 0


def is_enabled() -> bool:
    """共享层是否启用。"""
    return _ENABLED


def set_enabled(flag: bool) -> None:
    """开关共享层（关闭后每次现算）。用于 A/B 对比与回滚。"""
    global _ENABLED
    _ENABLED = bool(flag)


def stats() -> Dict[str, int]:
    """命中/未命中/淘汰计数与当前条目数（供验证与观测）。"""
    with _lock:
        return {"hits": _hits, "misses": _misses, "evictions": _evictions, "entries": len(_cache)}


def reset() -> None:
    """清空缓存并归零计数。"""
    global _hits, _misses, _evictions
    with _lock:
        _cache.clear()
        _hits = 0
        _misses = 0
        _evictions = 0


def _digest(*arrays: np.ndarray) -> bytes:
    """输入数组的字节摘要（blake2b-128，避免奇偶碰撞把不同数据算成同一 key）。"""
    h = hashlib.blake2b(digest_size=16)
    for a in arrays:
        h.update(np.ascontiguousarray(a, dtype=float).tobytes())
    return h.digest()


def _shared(tag: str, params: Tuple[Any, ...], inputs: Tuple[np.ndarray, ...], compute):
    """按 (tag, params, 输入摘要) 记忆化；关闭时直接现算。"""
    global _hits, _misses, _evictions

    if not _ENABLED:
        return compute()

    key = (tag, params, _digest(*inputs))
    with _lock:
        hit = _cache.get(key)
        if hit is not None:
            _hits += 1
            _cache.move_to_end(key)
            return hit

    # 锁外计算：numpy 内部会释放 GIL，持锁计算会把 16 worker 串行化。
    # 并发未命中时可能重复计算同一条，但结果相同，只是白做一次。
    value = compute()
    with _lock:
        _cache[key] = value
        _cache.move_to_end(key)
        while len(_cache) > _MAX_ENTRIES:
            _cache.popitem(last=False)
            _evictions += 1
        _misses += 1
    return value


def shared_rolling_mean(values, window: int, min_periods: Optional[int] = None) -> np.ndarray:
    """``rolling_mean`` 的共享版。``min_periods=None`` 与 ``=window`` 归一到同一 key。"""
    arr = np.asarray(values, dtype=float)
    mp = window if min_periods is None else min_periods
    return _shared("mean", (window, mp), (arr,), lambda: rolling_mean(arr, window, min_periods))


def shared_rolling_std(
    values, window: int, ddof: int = 1, min_periods: Optional[int] = None
) -> np.ndarray:
    """``rolling_std`` 的共享版。"""
    arr = np.asarray(values, dtype=float)
    mp = window if min_periods is None else min_periods
    return _shared(
        "std", (window, ddof, mp), (arr,), lambda: rolling_std(arr, window, ddof, min_periods)
    )


def shared_atr(high, low, close, period: int = 14) -> np.ndarray:
    """``atr``（Wilder 口径）的共享版。

    传 ndarray 与传 Series 结果逐位相同：``atr`` 的 NaN 回退分支只用入参 index 构造
    临时 Series，而 pandas ``ewm`` 的取值与 index 无关。
    注意 ``indicators.atr`` 返回的是 **Series**（``_to_series``），这里统一转成 ndarray，
    与其余 shared_* 的返回类型保持一致，调用方一律用位置索引。
    """
    h = np.asarray(high, dtype=float)
    lows = np.asarray(low, dtype=float)
    c = np.asarray(close, dtype=float)
    return _shared("atr", (period,), (h, lows, c), lambda: atr_array(h, lows, c, period))


def shared_macd(
    close, fast: int = 10, slow: int = 20, signal: int = 7
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``macd`` 的共享版，返回 ``(dif, dea, hist)`` 三个 ndarray。"""

    def _compute() -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        return macd_arrays(c, fast=fast, slow=slow, signal=signal)

    c = np.asarray(close, dtype=float)
    return _shared("macd", (fast, slow, signal), (c,), _compute)


def shared_wilder_rsi(close, period: int = 14) -> np.ndarray:
    """``wilder_rsi`` 的共享版，返回 ndarray。"""
    c = np.asarray(close, dtype=float)
    return _shared("rsi", (period,), (c,), lambda: wilder_rsi_array(c, period))


def shared_kdj(
    high, low, close, window: int = 9, min_periods: int = 9
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """``kdj_arrays`` 的共享版，返回 ``(k, d, j, rsv)``。"""
    h = np.asarray(high, dtype=float)
    lows = np.asarray(low, dtype=float)
    c = np.asarray(close, dtype=float)
    return _shared(
        "kdj", (window, min_periods), (h, lows, c), lambda: kdj_arrays(h, lows, c, window, min_periods)
    )
