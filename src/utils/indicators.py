# -*- coding: utf-8 -*-
"""指标数学的唯一实现点。

只收纳**口径已统一**的指标：同一个指标在全仓只保留一个实现，调用方一律委托到这里，
避免同名指标在不同模块各写一份、口径悄悄分叉（窗口默认值、平滑方式、兜底值各不相同）。

本模块只做纯数学，不做业务判定、不负责取数、不读取配置。

已收录：
- ``wilder_rsi``：Wilder's EMA / SMMA 口径 RSI，供 ``src/stock_analyzer.py``（报告链路）
  与 ``src/services/alert_indicators.py``（告警链路）共用同一份公式；
- ``macd``：MACD 三线，柱统一为国内行情软件口径 ``(DIF - DEA) × MACD_HIST_SCALE``；
- ``annualized_volatility``：年化波动率，统一 ``sqrt(ANNUALIZATION_DAYS)``（252）且**返回比率**
  （0.15 表示 15%），依赖它的阈值必须同批写成比率；
- ``atr``：ATR，Wilder 平滑 + 标准三分量 TR（``prev_close`` 两项不可省）；
- ``sharpe_ratio``：夏普比率，标准定义（逐期超额均值/标准差 × ``sqrt(periods)``），
  年化无风险利率见 ``RISK_FREE_RATE_ANNUAL``。

注意：审计列出的 5 组「同名却算出不同数」的口径分叉（RSI / MACD 柱 / ATR / 年化波动率 /
夏普）至此已全部收敛到此。本模块只收**口径已统一**的指标，尚未统一的一律不收，以免造成
「看起来已统一」的假象。

去重已完成：``macd`` 现覆盖全仓 7 处产出点——5 处日线（``quant_data_engine``、``t0_engine``、
``stock_analyzer``、``market_scan_service``、``api/v1/endpoints/kline.py``）与 2 处**周线**
（``core/kline_predictor._compute_weekly``、``quant.enhanced_ml_engine``）。其中
``market_scan_service`` 与 ``enhanced_ml_engine`` 的函数内**已有同名局部变量** ``macd``，
模块级名字在函数内会被遮蔽（直接调用即 UnboundLocalError），故导入取别名 ``calc_macd``。
有意保留的 1 处仍是 ``alert_indicators._evaluate_macd``：它产出的是 **DIF−DEA 差值**
（规则为穿越零轴、且不产出柱字段），不是柱——改它只会让已落库的 ``observed_value`` 翻倍。

``atr`` 的 3 处内联实现（``stock_analyzer`` / ``quant.intraday_quant_engine`` /
``quant.stock_history_pattern_engine``）已同样改为委托。另注 ``market_regime`` 的
``atr_pct20`` **不是 ATR**——它只取 ``high-low``，实为 20 日平均振幅，已更名为
``amplitude_pct20``（该键全仓无读取方，改名无兼容代价）。

``sharpe_ratio`` 另有一处**第三方口径**不在守卫内：``src/core/backtest/engine.py`` 的夏普
取自 vectorbt 库内部，``freq='D'`` 下按 365 天年化、且默认**不扣**无风险利率，与上述两处
不同。属第三方库行为，本仓不复刻其公式，仅登记偏差。
"""

from __future__ import annotations

from typing import Optional, Tuple

import numpy as np
import pandas as pd

# MACD 柱的缩放因子。
# 国内行情软件（通达信 / 同花顺等）显示的 MACD 柱是 (DIF - DEA) × 2，而不是裸差值；
# 仓内多处实现曾一半乘 2、一半不乘，同一根柱相差整整一倍。这里把因子显式命名作为唯一
# 口径：凡依赖柱**绝对幅度**的下游阈值，都必须写成 `基准值 * MACD_HIST_SCALE`，
# 这样改动缩放因子时判定结果会一并保持，不会悄悄改变触发率。
MACD_HIST_SCALE = 2


# ── 滚动窗口原语（numpy 实现）──────────────────────────────────────────────
# 用途：替掉热路径上的 ``Series.rolling(w).mean()/std()/sum()``。
# pandas 每次调用都要构造 Window 对象并做一轮 dtype/索引校验，120 行实测固定开销
# ~120–275µs，而 120 行的算术本身只有几微秒。
#
# **数值口径差异（务必知悉）**：pandas 的 ``roll_mean/roll_std`` 用「滑动累计 + 补偿」
# 逐点更新，本实现用前缀和（满窗无 NaN）或窗口视图逐窗求和，两者不逐位相等：
# mean/sum 相对偏差 ≤4 ULP（实测 3.0e-15），std 实测 6.0e-14。
# 该量级远低于任何业务阈值（价格 ~50 元时绝对差 ~1e-13），且已由
# tests/test_metric_convergence.py 的 drift-bound 用例锁定上限。
# 含 NaN 时走窗口视图 + 有效样本计数，与 pandas 的 skipna/min_periods 语义一致。
#
# 快路径选择：mean/sum 用前缀和（满窗无 NaN）；std 用窗口视图上的 ``ndarray.var(axis=1)``
# （满窗无 NaN，numpy 的 var 同样两趟）；min/max 用补 ±inf 的窗口视图一次 C 归约。
# 三者的 ramp-up 位次与非无 NaN 场景才落回逐窗显式计算——实测该组合比 pandas 的
# `Window` 逐次构造快 2 倍以上。


def _rolling_window_view(x: np.ndarray, window: int) -> np.ndarray:
    """第 i 行 = 以 i 结尾的 window 长窗口（窗口不足处补 NaN）。"""
    padded = np.concatenate((np.full(window - 1, np.nan, dtype=float), x))
    return np.lib.stride_tricks.sliding_window_view(padded, window)


def _full_window_fast_path(x: np.ndarray, window: int, min_periods: int) -> bool:
    """满窗 + 无 NaN + 序列够长时可用前缀和快路径。"""
    return min_periods == window and x.shape[0] >= window and not np.isnan(x).any()


def _rolling_sum_count(x: np.ndarray, window: int, min_periods: int) -> Tuple[np.ndarray, np.ndarray]:
    """含 NaN / 未满窗场景的窗口和与有效计数（O(n) 前缀和，NaN 跳过）。

    旧实现用窗口视图 ``sliding_window_view`` 构造 ``(n, window)`` 矩阵再掩码求和：
    130 行 × 60 窗要分配 ~1 万个元素的掩码与浮点临时数组（MA60/min_periods=20 实测
    ~36µs）；改前缀和后只分配两个长度 n+1 的累加数组，同参数 ~9µs（4×）。
    数值口径与窗口视图版一致：都是窗口内有效值顺序累加，与 pandas 的补偿累计差异
    保持在 test_metric_convergence 的 1e-13 相对上限内。
    """
    n = x.shape[0]
    valid = ~np.isnan(x)
    filled = np.where(valid, x, 0.0)
    sums_cs = np.empty(n + 1, dtype=float)
    sums_cs[0] = 0.0
    np.cumsum(filled, out=sums_cs[1:])
    counts_cs = np.empty(n + 1, dtype=float)
    counts_cs[0] = 0.0
    np.cumsum(valid, out=counts_cs[1:])
    starts = np.maximum(np.arange(n) - window + 1, 0)
    sums = sums_cs[1:] - sums_cs[starts]
    counts = counts_cs[1:] - counts_cs[starts]
    return sums, counts


def rolling_mean(values, window: int, min_periods: Optional[int] = None) -> np.ndarray:
    """``Series.rolling(window, min_periods).mean()`` 的 numpy 实现。"""
    x = np.asarray(values, dtype=float)
    n = x.shape[0]
    out = np.full(n, np.nan, dtype=float)
    if n == 0 or window <= 0:
        return out
    if min_periods is None:
        min_periods = window
    if _full_window_fast_path(x, window, min_periods):
        cs = np.concatenate(([0.0], np.cumsum(x)))
        out[window - 1:] = (cs[window:] - cs[:-window]) / window
        return out
    sums, counts = _rolling_sum_count(x, window, min_periods)
    means = sums / np.where(counts == 0, 1, counts)
    return np.where(counts >= min_periods, means, np.nan)


def rolling_sum(values, window: int, min_periods: Optional[int] = None) -> np.ndarray:
    """``Series.rolling(window, min_periods).sum()`` 的 numpy 实现。"""
    x = np.asarray(values, dtype=float)
    n = x.shape[0]
    out = np.full(n, np.nan, dtype=float)
    if n == 0 or window <= 0:
        return out
    if min_periods is None:
        min_periods = window
    if _full_window_fast_path(x, window, min_periods):
        cs = np.concatenate(([0.0], np.cumsum(x)))
        out[window - 1:] = cs[window:] - cs[:-window]
        return out
    sums, counts = _rolling_sum_count(x, window, min_periods)
    return np.where(counts >= min_periods, sums, np.nan)


def rolling_std(values, window: int, ddof: int = 1, min_periods: Optional[int] = None) -> np.ndarray:
    """``Series.rolling(window, min_periods).std(ddof=ddof)`` 的 numpy 实现。

    窗口已填满且无 NaN 时走零拷贝窗口视图上的 ``ndarray.var(axis=1)``：numpy 的 var 同样是
    两趟算法（先窗内均值、再偏差平方和），与下方逐窗两趟同量级，不会退化成
    ``E[x²]-E[x]²`` 在价格量级上的 1e-11 级灾难性抵消；含 NaN、或窗口未填满的位次仍走逐窗两趟。
    """
    x = np.asarray(values, dtype=float)
    n = x.shape[0]
    out = np.full(n, np.nan, dtype=float)
    if n == 0 or window <= 0:
        return out
    if min_periods is None:
        min_periods = window
    if min_periods < window:
        rows = min(window - 1, n)
        if rows > 0:
            out[:rows] = _two_pass_std(_rolling_window_view(x, window)[:rows], ddof, min_periods)
    if n < window:
        return out
    if not np.isnan(x).any():
        if window > ddof:
            view = np.lib.stride_tricks.sliding_window_view(x, window)
            out[window - 1:] = np.sqrt(view.var(axis=1, ddof=ddof))
    else:
        out[window - 1:] = _two_pass_std(_rolling_window_view(x, window)[window - 1:], ddof, min_periods)
    return out


def _two_pass_std(win: np.ndarray, ddof: int, min_periods: int) -> np.ndarray:
    """对 ``(m, window)`` 窗口矩阵逐窗做两趟标准差（NaN 按 skipna 处理，整窗全 NaN → NaN）。"""
    valid = ~np.isnan(win)
    counts = valid.sum(axis=1)
    filled = np.where(valid, win, 0.0)
    means = filled.sum(axis=1) / np.where(counts == 0, 1, counts)
    dev2 = np.where(valid, (filled - means[:, None]) ** 2, 0.0).sum(axis=1)
    denom = counts - ddof
    ok = (counts >= min_periods) & (denom > 0)
    return np.where(ok, np.sqrt(dev2 / np.where(denom == 0, 1, denom)), np.nan)


def rolling_extreme(values, window: int, mode: str, min_periods: int = 1) -> np.ndarray:
    """``Series.rolling(window, min_periods).min()/.max()`` 的 numpy 实现。

    ``mode`` 取 ``"min"`` / ``"max"``。无 NaN 时把窗口视图前置补 ``±inf`` 后一次 C 归约，
    ramp-up 阶段的短窗口自动退化为「前缀极值」（与 ``min_periods=1`` 一致），
    ``min_periods`` 大于 1 时裁掉前 ``min_periods-1`` 个位次。
    含 NaN 时走逐窗掩码归约，按 skipna 处理（与 pandas 一致；整窗全 NaN 结果为 NaN）。
    """
    x = np.asarray(values, dtype=float)
    n = x.shape[0]
    if n == 0 or window <= 0:
        return np.full(n, np.nan, dtype=float)
    if not np.isnan(x).any():
        pad = np.inf if mode == "min" else -np.inf
        padded = np.concatenate((np.full(window - 1, pad, dtype=float), x))
        view = np.lib.stride_tricks.sliding_window_view(padded, window)
        reduced = view.min(axis=1) if mode == "min" else view.max(axis=1)
        if min_periods > 1:
            reduced[:min_periods - 1] = np.nan
        return reduced
    win = _rolling_window_view(x, window)
    counts = (~np.isnan(win)).sum(axis=1)
    if mode == "min":
        reduced = np.fmin.reduce(np.where(np.isnan(win), np.inf, win), axis=1)
    else:
        reduced = np.fmax.reduce(np.where(np.isnan(win), -np.inf, win), axis=1)
    ok = (counts >= min_periods) & (counts > 0)
    return np.where(ok, reduced, np.nan)


def rolling_min(values, window: int, min_periods: int = 1) -> np.ndarray:
    """``Series.rolling(window, min_periods).min()`` 的 numpy 实现。"""
    return rolling_extreme(values, window, "min", min_periods)


def rolling_max(values, window: int, min_periods: int = 1) -> np.ndarray:
    """``Series.rolling(window, min_periods).max()`` 的 numpy 实现。"""
    return rolling_extreme(values, window, "max", min_periods)


def rolling_shift(values, periods: int) -> np.ndarray:
    """``Series.shift(periods)`` 的 numpy 实现（前置补 NaN）。"""
    x = np.asarray(values, dtype=float)
    n = x.shape[0]
    out = np.full(n, np.nan, dtype=float)
    if n == 0 or periods <= 0:
        return x.copy() if periods == 0 else out
    if periods < n:
        out[periods:] = x[:n - periods]
    return out


def kdj_arrays(
    high,
    low,
    close,
    window: int = 9,
    min_periods: int = 9,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """KDJ (9, 3, 3) 的 ndarray 版，返回 ``(k, d, j, rsv)``。

    - RSV = ``100 * (close - low_min) / (high_max - low_min + 1e-8)``（分母加 1e-8 防除零，
      与 ``quant_data_engine._calculate_indicators`` / ``market_scan_service._count_golden_crosses``
      既有口径一致；``kline_predictor`` 的 min_periods=1 变体走独立实现，不在此列）；
    - K/D 为 ``ewm(com=2, adjust=False)``（alpha=1/3），``J = 3K - 2D``；
    - 含 NaN 缺口时回退 pandas 原生 ``ewm``（``ignore_na=False`` 位置加权），与既有实现逐值一致。
    """
    h = np.asarray(high, dtype=float)
    low_arr = np.asarray(low, dtype=float)
    c = np.asarray(close, dtype=float)
    low_min = rolling_min(low_arr, window, min_periods=min_periods)
    high_max = rolling_max(h, window, min_periods=min_periods)
    rsv = 100.0 * (c - low_min) / (high_max - low_min + 1e-8)
    nan_mask = np.isnan(rsv)
    gap = False
    if nan_mask.any():
        first_valid = np.flatnonzero(~nan_mask)
        gap = True if first_valid.size == 0 else bool(nan_mask[first_valid[0]:].any())
    if gap:
        rsv_series = pd.Series(rsv)
        k_series = rsv_series.ewm(com=2, adjust=False).mean()
        k = k_series.to_numpy()
        d = k_series.ewm(com=2, adjust=False).mean().to_numpy()
    else:
        k = _ewma_adjust_false(rsv, 1.0 / 3.0)
        d = _ewma_adjust_false(k, 1.0 / 3.0)
    return k, d, 3 * k - 2 * d, rsv


def _ewma_adjust_false(values, alpha: float) -> np.ndarray:
    """``ewm(alpha=alpha, adjust=False).mean()`` 的 numpy 递推实现（纯数组，不建 Series）。

    - 递推式与 pandas cython 的同名分支形式相同：``acc = acc * (1 - alpha) + alpha * x[i]``。
      **但并非逐位相同**：实测与 ``pandas.ewm(adjust=False)`` 在无 NaN 序列上仍有
      1e-16～3e-13（几个 ULP）的差异（27 个无 NaN 组合中 12 个有差）——pandas 的
      cython 分支在 alpha 换算与中途舍入点上与本实现不同。既有的 MACD / ATR 与 pandas
      对照用例走 ``assert_series_equal`` 默认容差（rtol=1e-5），守的是**量级**而非逐位。
    - **NaN 语义**：此处实现等价于 pandas ``ignore_na=True``（遇 NaN 跳过并保持当前 acc）。
      pandas 默认的 ``ignore_na=False`` 会按「位置加权」（NaN 也要推进衰减）且公式随 alpha 变化，
      与跳过语义不同。含 NaN 的调用点**不要**用本函数——由调用方在入口判 NaN 后回退
      pandas 原生口径（见 :func:`macd` / :func:`atr`）。:func:`wilder_rsi` 的 gain/loss
      经 ``where(..., 0)`` 后天然无 NaN，可直接用本函数。
    - pandas ``ewm`` 每次调用要构造 Window 对象（120 行实测 ~150µs），此实现只做纯算术。
    - **实现细节**：先转成 Python float 列表再递推。numpy 标量的每次算术都要走 ufunc
      派发并产生 np.float64 装箱，120 行单次实测 67µs；换成 Python float 后 35µs（1.9×）。
      IEEE754 下 Python float 与 np.float64 的 double 运算逐位一致，且表达式树
      （``(acc * one_minus) + (alpha * v)``）与求值顺序完全不变，因此**与改写前的本实现
      逐位相同**（15 类输入数组 × 3 个 alpha 共 45 组合实测 0 差异，含前导/中间/全 NaN 与 Inf）。
    """
    arr = np.asarray(values, dtype=float)
    n = arr.shape[0]
    if n == 0:
        return np.full(0, np.nan, dtype=float)
    x = arr.tolist()
    # 未 started 的位次保持 NaN（与 ``np.full(n, np.nan)`` 版语义一致）
    out = [float("nan")] * n
    acc = 0.0
    started = False
    one_minus = 1.0 - alpha
    for i in range(n):
        v = x[i]
        if v == v:  # 非 NaN；用自比较避开 np.isnan 的每条调用开销
            if started:
                acc = acc * one_minus + alpha * v
            else:
                acc = v
                started = True
        if started:
            out[i] = acc
    return np.array(out, dtype=float)


def _to_series(arr: np.ndarray, like) -> pd.Series:
    """把 numpy 结果包回 Series，沿用入参 index（调用方按 index 与 df 对齐）。"""
    return pd.Series(arr, index=getattr(like, "index", None))


def macd_arrays(
    close,
    fast: int = 10,
    slow: int = 20,
    signal: int = 7,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``macd`` 的 ndarray 版（不构造 3 个 pandas Series）。

    ``macd`` 的返回值需要 Series（调用方按 index 对齐）；而 ``shared_macd`` /
    ``_calculate_indicators`` 等热路径拿到后立刻转回 ndarray，3 次 Series 构造
    （~15µs/次）纯属浪费。两条路径共用本函数，数值逐位相同。
    """
    arr = np.asarray(close, dtype=float)
    if np.isnan(arr).any():
        # 罕见分支：close 含 NaN 时回退 pandas 原生 ewm（ignore_na=False 的位置加权），
        # 保证与改写前的数值口径逐位一致。生产链路 close 由行情源给出，无 NaN，
        # 因此热路径永远走下面的 numpy 递推。
        s = pd.Series(arr, index=getattr(close, "index", None))
        ema_fast = s.ewm(span=fast, adjust=False).mean()
        ema_slow = s.ewm(span=slow, adjust=False).mean()
        dif = ema_fast - ema_slow
        dea = dif.ewm(span=signal, adjust=False).mean()
        return dif.to_numpy(), dea.to_numpy(), ((dif - dea) * MACD_HIST_SCALE).to_numpy()
    ema_fast = _ewma_adjust_false(arr, 2.0 / (fast + 1))
    ema_slow = _ewma_adjust_false(arr, 2.0 / (slow + 1))
    dif = ema_fast - ema_slow
    dea = _ewma_adjust_false(dif, 2.0 / (signal + 1))
    return dif, dea, (dif - dea) * MACD_HIST_SCALE


def macd(
    close: pd.Series,
    fast: int = 10,
    slow: int = 20,
    signal: int = 7,
) -> Tuple[pd.Series, pd.Series, pd.Series]:
    """MACD 三线，返回 ``(dif, dea, hist)``。

    默认参数已锁定为 10-20-7（快线 10 / 慢线 20 / 信号线 7），全站统一口径；
    调用方如需覆盖必须显式传参，不应依赖旧默认 12-26-9。

    ``hist`` 按国内行情软件口径取 ``(dif - dea) * MACD_HIST_SCALE``；
    ``dif`` 与 ``dea`` 不受缩放影响。快慢线、信号线一律用 ``ewm(adjust=False)`` 平滑
    （span → alpha 的换算与 pandas 一致：``alpha = 2 / (span + 1)``）。
    """
    dif, dea, hist = macd_arrays(close, fast=fast, slow=slow, signal=signal)
    return _to_series(dif, close), _to_series(dea, close), _to_series(hist, close)


def wilder_rsi_array(close, period: int) -> np.ndarray:
    """``wilder_rsi`` 的 ndarray 版（不构造 Series）。"""
    arr = np.asarray(close, dtype=float)
    n = arr.shape[0]
    if n == 0:
        return arr.copy()
    delta = np.empty(n, dtype=float)
    delta[0] = np.nan
    if n > 1:
        np.subtract(arr[1:], arr[:-1], out=delta[1:])
    # 与 pandas ``delta.where(delta > 0, 0)`` / ``-delta.where(delta < 0, 0)`` 等价：
    # 首元素 delta 为 NaN，两个条件均为 False → gain/loss 均为 0.0（不是 NaN）。
    with np.errstate(invalid="ignore"):
        gain = np.where(delta > 0, delta, 0.0)
        loss = np.where(delta < 0, -delta, 0.0)
    alpha = 1.0 / period
    avg_gain = _ewma_adjust_false(gain, alpha)
    avg_loss = _ewma_adjust_false(loss, alpha)
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = avg_gain / avg_loss
        rsi = 100.0 - 100.0 / (1.0 + rs)
    np.copyto(rsi, 50.0, where=np.isnan(rsi))  # fillna(50)
    return rsi


def wilder_rsi(close: pd.Series, period: int) -> pd.Series:
    """Wilder's EMA / SMMA 口径 RSI。

    与 rolling 均线（SMA）口径不同：先对收盘价取差分，再对涨幅与跌幅分别做
    ``ewm(alpha=1/period, adjust=False)`` 平滑，因此数值与常见行情软件/图表工具一致。

    序列开头样本不足时结果为 NaN，统一以中性值 50 兜底；分母为 0（区间内无下跌）时
    由 ``rs = inf`` 天然得到 100，与 50 的中性兜底不冲突。
    """
    return _to_series(wilder_rsi_array(close, period), close)


# 年化因子：一年交易日数。仓内此前并用 244 / 252，现统一为 252。
# 注意：A 股实际年均交易日约 243-244 天，改用它会使数值整体乘 sqrt(244/252)≈0.9841；
# 选 252 是因为仓内 5/6 处本就按 252 计算，且两处已经按「比率」写公式，收敛面最小。
ANNUALIZATION_DAYS = 252


def annualized_volatility(
    close: pd.Series,
    window: Optional[int] = None,
    ddof: int = 1,
) -> float:
    """年化波动率，**返回比率**（0.15 表示 15%）。

    - 口径：日收益率标准差 × sqrt(ANNUALIZATION_DAYS)，ddof 默认 1（与 pandas 默认一致）
    - ``window`` 为 None 时用全序列；否则取最近 ``window`` 根
    - 样本不足（有效收益率 < 2）时返回 0.0，由调用方决定自己的兜底策略
    """
    series = close.tail(window) if window else close
    returns = series.pct_change().dropna()
    if len(returns) < 2:
        return 0.0
    return float(returns.std(ddof=ddof) * (ANNUALIZATION_DAYS ** 0.5))

# 年化无风险利率（默认 3%）。夏普等风险调整指标的 rf 一律引用此处，避免各处各写一个字面量。
RISK_FREE_RATE_ANNUAL = 0.03


def sharpe_ratio(
    returns: pd.Series,
    risk_free_rate: float = RISK_FREE_RATE_ANNUAL,
    periods: int = ANNUALIZATION_DAYS,
    ddof: int = 1,
) -> float:
    """夏普比率，**标准定义**：逐期超额收益的均值 ÷ 其标准差，再按 ``sqrt(periods)`` 年化。

    ``risk_free_rate`` 按**年化**给入，内部折算为逐期（``risk_free_rate / periods``）；
    这与「年化超额收益 ÷ 年化波动」数值等价——折算后的 rf 乘 ``sqrt(periods)`` 正好还原
    ``risk_free_rate / (std × sqrt(periods))``，两种写法结果一致。

    **分子取逐期超额均值的算术年化，不取「几何年化收益 − rf」**。后者受波动拖累而系统性
    偏低、且当逐期均值明显为负时会被几何复利的 -100% 地板反向拉高，与标准定义的最大值
    不在同一口径上。实测 4885 只 A 股近 252 个交易日的净值序列：算术口径比几何口径中位数
    高 **0.144**（p95 +0.294、p5 −0.458，79.2% 的样本算术更高），成对次序翻转 1.58%、
    秩相关 0.9983——量级不大但足以改变「按夏普选最优组合」的排序，故必须择一，取标准定义。

    样本不足（< 2）或标准差为 0 / 非有限时返回 0.0，由调用方决定兜底策略。判零用严格
    ``> 0``：全程空仓等**精确全零**收益的标准差恰为 0，会被兜住；而「恒定但非零」的收益
    （如每日固定 +0.1%）在浮点下标准差是极小的正数，会算出天文数字——该序列在真实净值
    路径上不可达，故不额外引入阈值把它一并吞掉（原实现的 ``std > 0`` 守卫同样如此）。
    """
    if len(returns) < 2:
        return 0.0
    std = float(returns.std(ddof=ddof))
    if not std > 0:  # 同时覆盖 0、负值与 NaN
        return 0.0
    mean_excess = float(returns.mean()) - risk_free_rate / periods
    return (mean_excess / std) * (periods ** 0.5)

def atr_array(
    high,
    low,
    close,
    period: int = 14,
) -> np.ndarray:
    """``atr`` 的 ndarray 版（不构造返回 Series）。"""
    h = np.asarray(high, dtype=float)
    low_arr = np.asarray(low, dtype=float)
    c = np.asarray(close, dtype=float)
    n = c.shape[0]
    if n == 0:
        return c.copy()
    prev_close = np.empty(n, dtype=float)
    prev_close[0] = np.nan
    if n > 1:
        prev_close[1:] = c[:-1]
    # np.fmax 与 pandas ``DataFrame.max(axis=1)``（skipna=True）等价：忽略 NaN 取最大，
    # 三项全为 NaN 时才是 NaN。TR 三项由同一批数组直接相减得到，无 Series 构造开销。
    tr = np.fmax(np.fmax(h - low_arr, np.abs(h - prev_close)), np.abs(low_arr - prev_close))
    if np.isnan(tr).any():
        # 罕见分支：high/low/close 同一根全缺时 TR 为 NaN，回退 pandas 原生口径。
        return (
            pd.Series(tr, index=getattr(close, "index", None))
            .ewm(alpha=1.0 / period, adjust=False)
            .mean()
            .to_numpy()
        )
    return _ewma_adjust_false(tr, 1.0 / period)


def atr(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    period: int = 14,
) -> pd.Series:
    """ATR(period)，Wilder 平滑（``ewm(alpha=1/period, adjust=False)``）。

    TR = ``max(high-low, |high-prev_close|, |low-prev_close|)``——prev_close 两项不可省，
    否则跳空/涨跌停日会系统性低估真实波幅。

    乘数不必随本口径迁移：A股日线 1,583,489 个样本实测
    ``ATR_wilder / ATR_sma`` 中位数 1.0123、均值 1.0272（p5 0.830 / p95 1.263），
    两种平滑的**量级几乎相同**，差别只在响应速度。因此「k × ATR」的 k 保持原值。
    """
    return _to_series(atr_array(high, low, close, period), close)


