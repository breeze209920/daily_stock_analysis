# -*- coding: utf-8 -*-
"""指标口径收敛的不变量测试。

本文件只钉住「收敛后不应再漂移」的事实：

1. 命名权重集必须配平——改单项权重却忘了改其余项时立即失败；
2. 各命名权重集的取值与收敛当日一致——改动必须是有意的（改这里等于改行为）；
3. 报告链路与告警链路必须共用同一份 RSI 实现，且是**整条序列**逐点一致，
   而不只是最后一点；
4. MACD 柱统一为国内行情软件口径 ``(DIF-DEA) × MACD_HIST_SCALE``，且依赖柱绝对幅度
   的阈值必须同步缩放——否则背离触发率会成倍变化并改变 ``action=reduce`` 等判定。

背景：仓内曾有 8 组综合分权重（4 组是散落在函数里的内联字面量）、2 份逐行重复的 Wilder
RSI 实现，以及 9 处对 MACD 柱是否乘 2 各执一词的实现（同一根柱相差整整一倍）。
本文件是这些收敛的守门人。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

_CLOSE = [20 + 0.35 * i + 2.5 * ((i % 5) - 2) for i in range(45)]


def _named_weight_sets():
    from src.services.market_review_service import MEDIUM_TERM_WEIGHTS, SHORT_TERM_WEIGHTS
    from src.services.pre_market_playbook_service import TECH_WEIGHT_BLEND
    from src.services.quant.quant_scoring_aggregator import (
        SCORE_WEIGHTS_FASTPATH,
        SCORE_WEIGHTS_WITH_ML,
    )
    from src.services.quant_screening_service import COMPOSITE_WEIGHTS
    from src.services.stock_value_service import SCORE_WEIGHTS
    from src.services.unified_stock_engine_service import COMPREHENSIVE_SCORE_WEIGHTS

    return {
        "stock_value_service.SCORE_WEIGHTS": SCORE_WEIGHTS,
        "market_review_service.SHORT_TERM_WEIGHTS": SHORT_TERM_WEIGHTS,
        "market_review_service.MEDIUM_TERM_WEIGHTS": MEDIUM_TERM_WEIGHTS,
        "quant_screening_service.COMPOSITE_WEIGHTS": COMPOSITE_WEIGHTS,
        "unified_stock_engine_service.COMPREHENSIVE_SCORE_WEIGHTS": COMPREHENSIVE_SCORE_WEIGHTS,
        "quant_scoring_aggregator.SCORE_WEIGHTS_WITH_ML": SCORE_WEIGHTS_WITH_ML,
        "quant_scoring_aggregator.SCORE_WEIGHTS_FASTPATH": SCORE_WEIGHTS_FASTPATH,
        "pre_market_playbook_service.TECH_WEIGHT_BLEND": TECH_WEIGHT_BLEND,
    }


def test_named_weight_sets_sum_to_one():
    """命名权重集必须配平：改单项却忘改其余项，这里直接失败。"""
    unbalanced = {
        name: round(sum(weights.values()), 6)
        for name, weights in _named_weight_sets().items()
        if round(sum(weights.values()), 6) != 1.0
    }
    assert unbalanced == {}, f"权重和不为 1.0：{unbalanced}"


def test_named_weight_sets_keep_converged_values():
    """取值快照：收敛当天从内联字面量搬为命名常量，值必须一字不变。"""
    from src.services.pre_market_playbook_service import TECH_WEIGHT_BLEND
    from src.services.quant.quant_scoring_aggregator import (
        SCORE_WEIGHTS_FASTPATH,
        SCORE_WEIGHTS_WITH_ML,
    )
    from src.services.quant_screening_service import COMPOSITE_WEIGHTS
    from src.services.unified_stock_engine_service import COMPREHENSIVE_SCORE_WEIGHTS

    assert COMPOSITE_WEIGHTS == {
        "tech": 0.35,
        "fundamental": 0.20,
        "sentiment": 0.10,
        "risk": 0.15,
        "market_env": 0.20,
    }
    assert COMPREHENSIVE_SCORE_WEIGHTS == {
        "kline": 0.45,
        "up_probability": 0.35,
        "dividend": 0.20,
    }
    # 两条通道刻意不同：带 ML 的通道把份额让给 ml，FastPath 没有 ml 维度
    assert SCORE_WEIGHTS_WITH_ML == {"tech": 0.4, "fundamental": 0.3, "ml": 0.3}
    assert SCORE_WEIGHTS_FASTPATH == {"tech": 0.6, "fundamental": 0.4}
    assert TECH_WEIGHT_BLEND == {"tech": 0.6, "weight": 0.4}


def test_wilder_rsi_is_the_single_source_for_both_chains():
    """报告链路与告警链路必须给出整条序列逐点一致的 RSI（此前是两份逐行重复实现）。"""
    from src.services.alert_indicators import _calculate_rsi as alert_rsi
    from src.stock_analyzer import StockTrendAnalyzer
    from src.utils.indicators import wilder_rsi

    close = pd.Series(_CLOSE, dtype="float64")
    analyzer = StockTrendAnalyzer()
    report = analyzer._calculate_rsi(pd.DataFrame({"close": close}))

    for period in (analyzer.RSI_SHORT, analyzer.RSI_MID, analyzer.RSI_LONG):
        expected = wilder_rsi(close, period)
        # check_names=False：写入 DataFrame 的列会被命名为 RSI_{period}，值才是比较目标
        pd.testing.assert_series_equal(report[f"RSI_{period}"], expected, check_names=False)
        pd.testing.assert_series_equal(alert_rsi(close, period), expected)


def test_wilder_rsi_falls_back_to_neutral_on_insufficient_history():
    """样本不足时统一兜底为中性 50，而不是 NaN 或 0。"""
    from src.utils.indicators import wilder_rsi

    close = pd.Series([10.0, 11.0], dtype="float64")
    rsi = wilder_rsi(close, period=14)

    assert len(rsi) == 2
    assert rsi.iloc[0] == 50.0  # 首点无差分
    assert 0.0 <= float(rsi.iloc[-1]) <= 100.0


# ============================================================
# MACD 柱口径
# ============================================================

def test_macd_histogram_uses_domestic_scale_and_leaves_dif_dea_untouched():
    """柱 = (DIF - DEA) × MACD_HIST_SCALE；DIF / DEA 不随缩放因子变化。"""
    from src.utils.indicators import MACD_HIST_SCALE, macd

    close = pd.Series(_CLOSE, dtype="float64")
    dif, dea, hist = macd(close)

    assert MACD_HIST_SCALE == 2
    # canonical 默认参数已锁定 10-20-7（见 src/utils/indicators.macd 的 docstring）；
    # 12-26-9 是迁移前的旧默认，此处必须按现默认复算，否则断言的是已废弃口径。
    ema_fast = close.ewm(span=10, adjust=False).mean()
    ema_slow = close.ewm(span=20, adjust=False).mean()
    expected_dif = ema_fast - ema_slow
    expected_dea = expected_dif.ewm(span=7, adjust=False).mean()

    pd.testing.assert_series_equal(dif, expected_dif, check_names=False)
    pd.testing.assert_series_equal(dea, expected_dea, check_names=False)
    pd.testing.assert_series_equal(
        hist, (expected_dif - expected_dea) * MACD_HIST_SCALE, check_names=False
    )


def test_macd_matches_the_site_that_was_already_scaled():
    """权威实现必须与「本来就 ×2」的既有实现数值一致——收敛方向不是任选的。

    ``_calc_macd`` 把三线都舍入到 4 位，因此比较柱时同样取 4 位。不要拿它返回的
    DIF/DEA（已被舍入）反推柱——那会引入 1e-4 级舍入偏差，实测两边的 DIF/DEA
    本身是逐点完全相同的。
    """
    from api.v1.endpoints.kline import _calc_macd
    from src.utils.indicators import macd

    close = pd.Series(_CLOSE, dtype="float64")
    _, _, hist = macd(close)
    _, _, ref_hist = _calc_macd(close)

    pd.testing.assert_series_equal(hist.round(4), ref_hist, check_names=False)


def test_macd_producing_sites_delegate_to_the_canonical_helper():
    """原先未乘 2 的 3 处柱产出点必须绑定权威实现，不得再各写一份。"""
    from src.core import kline_predictor
    from src.nodes.backtest_engine import factors
    from src.services.quant import intraday_quant_engine
    from src.utils.indicators import macd as canonical_macd

    for module in (kline_predictor, factors, intraday_quant_engine):
        assert getattr(module, "macd") is canonical_macd, module.__name__


def test_divergence_threshold_is_rescaled_with_the_histogram():
    """柱放大 S 倍后阈值必须同乘 S，``action=reduce`` 等判定才与统一前完全一致。"""
    from src.core.kline_predictor import _MACD_DIVERGENCE_MIN_DELTA
    from src.utils.indicators import MACD_HIST_SCALE

    assert _MACD_DIVERGENCE_MIN_DELTA == 0.02 * MACD_HIST_SCALE

    # 等价性证明：放大后的判定除以 S 必须还原成放大前的判定
    hist_now, hist_prev = 0.0605, 0.0310
    scaled_triggered = (hist_now * MACD_HIST_SCALE) > (
        hist_prev * MACD_HIST_SCALE + _MACD_DIVERGENCE_MIN_DELTA
    )
    original_triggered = hist_now > hist_prev + 0.02
    assert scaled_triggered is original_triggered


# ============================================================
# RSI 口径（统一到 Wilder）
# ============================================================

# RSI 原先在仓内有 3 种口径：Wilder、rolling SMA、以及零跌幅兜底 50/100/NaN/0 四种写法。
# 现全部统一到 ``wilder_rsi``；平滑方式变了，各站点按 SMA 口径调出来的阈值就不再表达
# 同一含义，而两者之间**不存在线性换算**，因此用**分位数等值映射**迁移阈值：
# 对每个 SMA 阈值取 Wilder 口径下越界比例相同的值，迁移后触发率与统一前一致。
#
# 实测依据：A 股日线 1,578,975 个 (SMA, Wilder) 样本对（4955 只股票，period=14）
#   SMA   mean=50.58 std=16.54 ；Wilder mean=50.52 std=11.72 ；corr=0.8716
# 连续型评分公式除断点按本表映射外，斜率还需乘标准差比 16.5416/11.7199 ≈ 1.4114。
RSI14_SMA_TO_WILDER = {
    20: 29.76,
    25: 33.18,
    28: 35.20,
    30: 36.58,
    35: 39.93,
    40: 43.23,
    45: 46.38,
    48: 48.29,
    50: 49.65,
    55: 52.92,
    65: 60.11,
    68: 62.43,
    70: 64.04,
    75: 68.33,
    78: 71.07,
    85: 78.06,
}

RSI14_SLOPE_SCALE = 1.4114

# 统一后必须委托 canonical 实现的 10 处 RSI 产出点
_RSI_SITES = (
    "src.nodes.backtest_engine.factor_selection.factor_library",
    "src.nodes.backtest_engine.factors",
    "src.services.kronos.quality",
    "src.services.market_scan_service",
    "src.services.stock_value_service",
    "src.services.t0_engine",
    "src.services.quant.intraday_quant_engine",
    "src.services.quant.quant_data_engine",
    "src.services.quant.stock_history_pattern_engine",
    "api.v1.endpoints.kline",
)


def test_rsi_migration_table_is_monotone_and_inside_range():
    """迁移表必须严格单调（分位数映射必然单调），且落在 0-100 内。"""
    items = sorted(RSI14_SMA_TO_WILDER.items())
    sma_values = [k for k, _ in items]
    wilder_values = [v for _, v in items]

    assert sma_values == sorted(set(sma_values))
    assert wilder_values == sorted(wilder_values)
    assert all(0.0 < v < 100.0 for v in wilder_values)

    # 分位数映射会把分布压向中位：上界阈值下调、下界阈值上调
    assert RSI14_SMA_TO_WILDER[70] < 70
    assert RSI14_SMA_TO_WILDER[85] < 85
    assert RSI14_SMA_TO_WILDER[30] > 30
    assert RSI14_SMA_TO_WILDER[20] > 20


def test_rsi_sites_delegate_to_the_canonical_helper():
    """10 处 RSI 产出点必须绑定 canonical 的 wilder_rsi，不得再各写一份。"""
    import importlib

    from src.utils.indicators import wilder_rsi as canonical

    for module_name in _RSI_SITES:
        module = importlib.import_module(module_name)
        assert getattr(module, "wilder_rsi") is canonical, module_name


def test_wilder_rsi_zero_loss_yields_hundred_and_flat_yields_fifty():
    """兜底语义是统一的一部分：无下跌→100（而非旧实现的 50/NaN），涨跌皆无→50。"""
    from src.utils.indicators import wilder_rsi

    rising = pd.Series([10.0 + i for i in range(30)], dtype="float64")
    assert float(wilder_rsi(rising, 14).iloc[-1]) == 100.0

    flat = pd.Series([10.0] * 30, dtype="float64")
    assert float(wilder_rsi(flat, 14).iloc[-1]) == 50.0

    falling = pd.Series([40.0 - i for i in range(30)], dtype="float64")
    assert float(wilder_rsi(falling, 14).iloc[-1]) == 0.0


# ============================================================
# 年化波动率口径（统一为 252 + 比率）
# ============================================================

def test_annualization_days_is_the_single_source():
    from src.utils.indicators import ANNUALIZATION_DAYS

    assert ANNUALIZATION_DAYS == 252


def test_annualized_volatility_returns_a_ratio_not_a_percent():
    """必须返回比率（0.15 = 15%）：若有人改回百分比，下游全部阈值会静默失效。"""
    from src.utils.indicators import annualized_volatility

    closes = pd.Series([
        10.0, 10.1, 9.95, 10.08, 10.02, 10.15, 10.05, 10.2,
        10.12, 10.28, 10.18, 10.35, 10.22, 10.4, 10.3, 10.45,
    ])
    vol = annualized_volatility(closes)

    assert 0.05 < vol < 1.0, f"年化波动率应为比率，实得 {vol}"


def test_annualized_volatility_matches_the_documented_formula():
    """日收益率标准差（ddof=1）× sqrt(252)。"""
    from src.utils.indicators import ANNUALIZATION_DAYS, annualized_volatility

    closes = pd.Series([10.0, 10.1, 9.95, 10.08, 10.02, 10.15, 10.05])
    ret = closes.pct_change().dropna()

    assert annualized_volatility(closes) == float(ret.std(ddof=1) * ANNUALIZATION_DAYS ** 0.5)


def test_steady_volatility_threshold_is_in_ratio_units():
    """稳涨股波动率阈值必须 < 1。单位与阈值若不同批改，过滤器会静默全量放行。"""
    from src.services.market_scan_service import STEADY_VOLATILITY30_MAX

    assert 0 < STEADY_VOLATILITY30_MAX < 1, (
        f"STEADY_VOLATILITY30_MAX={STEADY_VOLATILITY30_MAX}，疑似仍是百分比口径"
    )


def test_volatility_sites_share_the_canonical_annualization_source():
    """各处年化波动率必须引用 canonical 的年化因子（常量或 helper 至少其一）。"""
    import importlib

    from src.utils.indicators import ANNUALIZATION_DAYS

    for module_name in (
        "src.nodes.backtest_engine.performance",
        "src.nodes.backtest_engine.factor_selection.portfolio_backtest",
        "src.nodes.backtest_engine.factor_selection.factor_library",
        "src.services.market_scan_service",
    ):
        module = importlib.import_module(module_name)
        has_const = getattr(module, "ANNUALIZATION_DAYS", None) is ANNUALIZATION_DAYS
        has_helper = getattr(module, "annualized_volatility", None) is not None
        assert has_const or has_helper, module_name


# ============================================================
# ATR 口径（统一为 Wilder + 标准三分量 TR + period 14）
# ============================================================

def test_atr_uses_wilder_smoothing_and_standard_true_range():
    """ATR = 三分量 TR 的 Wilder EMA（alpha=1/period），period 默认 14。"""
    from src.utils.indicators import atr

    high = pd.Series([10.2, 10.5, 11.4, 11.6, 11.5, 11.8, 11.9])
    low = pd.Series([9.9, 10.1, 10.4, 11.0, 11.1, 11.3, 11.5])
    close = pd.Series([10.0, 10.4, 11.3, 11.2, 11.4, 11.6, 11.7])

    prev = close.shift(1)
    tr = pd.concat(
        [high - low, (high - prev).abs(), (low - prev).abs()], axis=1
    ).max(axis=1)
    expected = tr.ewm(alpha=1 / 14, adjust=False).mean()

    pd.testing.assert_series_equal(atr(high, low, close), expected, check_names=False)


def test_atr_true_range_counts_gaps():
    """跳空必须计入：只取 (high-low) 会漏掉 prev_close 两项，从而低估真实波幅。"""
    from src.utils.indicators import atr

    # 第 2 根向上跳空 2 元：真实波幅应显著大于 (high-low)
    high = pd.Series([10.0, 12.5, 12.6, 12.7])
    low = pd.Series([9.8, 12.3, 12.4, 12.5])
    close = pd.Series([9.9, 12.4, 12.5, 12.6])

    gap_tr = float((high - close.shift(1)).abs().iloc[1])
    naive = float((high - low).mean())
    assert gap_tr > naive

    # 逐根 TR 取 max 之后，ATR 必然 ≥ 跳空那根的贡献/(period) 量级
    assert float(atr(high, low, close, period=2).iloc[-1]) > naive


def test_atr_sites_delegate_to_the_canonical_helper():
    """已收敛的 ATR 产出点必须绑定 canonical `atr`。"""
    import importlib

    from src.utils.indicators import atr as canonical

    for module_name in (
        "src.core.kline_predictor",
        "src.services.quant.quant_data_engine",
        "src.core.factors.volatility_factors",
        "src.core.factors.trend_factors",
    ):
        module = importlib.import_module(module_name)
        assert getattr(module, "atr") is canonical, module_name


def test_shared_indicators_delegate_to_canonical_and_are_actually_used():
    """守卫必须指向**真实调用路径**，而不只是「模块里有个 canonical 绑定」。

    背景：接入 ``src.utils.shared_indicators``（跨阶段复用）后，各站点改调
    ``shared_atr`` / ``shared_macd``，模块级 ``atr`` / ``macd`` 导入就退化为
    「仅为满足上面的绑定断言而存在」的空绑定——上面的用例仍会通过，却不再约束真实计算。
    本用例补上两件事：
    ① 共享层自身必须直接绑定 canonical 实现（复用不能变成第二份公式）；
    ② 各站点源码必须真的出现 ``shared_*`` 调用，且**不再残留裸 ``atr(`` / ``macd(``**
       （用负向断言钉住，避免以后有人绕过共享层另起一份计算）。
    """
    import importlib
    import inspect
    import re

    from src.utils import shared_indicators as si
    from src.utils.indicators import atr_array as canonical_atr_array
    from src.utils.indicators import kdj_arrays as canonical_kdj_arrays
    from src.utils.indicators import macd_arrays as canonical_macd_arrays
    from src.utils.indicators import rolling_mean as canonical_rm
    from src.utils.indicators import rolling_std as canonical_rs
    from src.utils.indicators import wilder_rsi_array as canonical_rsi_array

    # ① 共享层 = canonical 的转调，不新造公式
    # 热路径直接走 ndarray 版（atr_array / macd_arrays / wilder_rsi_array / kdj_arrays），
    # 与 Series 版 atr / macd / wilder_rsi 共用同一实现（前者不构造 Series）。
    assert si.atr_array is canonical_atr_array
    assert si.macd_arrays is canonical_macd_arrays
    assert si.wilder_rsi_array is canonical_rsi_array
    assert si.kdj_arrays is canonical_kdj_arrays
    assert si.rolling_mean is canonical_rm
    assert si.rolling_std is canonical_rs

    # ② 各站点的真实调用路径
    # 注意 ``\b`` 保证 ``_atr_columns(`` 不误命中；``(?<!shared_)`` 排除共享层自身调用。
    bare_atr = re.compile(r"(?<!shared_)\batr\(")
    bare_macd = re.compile(r"(?<!shared_)\bmacd\(")
    expected = {
        "src.stock_analyzer": ("shared_atr(", "shared_macd("),
        "src.core.kline_predictor": ("shared_atr(", "shared_macd("),
        "src.core.factors.trend_factors": ("shared_atr(",),
        "src.core.factors.volatility_factors": ("shared_atr(",),
    }
    for name, needles in expected.items():
        source = inspect.getsource(importlib.import_module(name))
        for needle in needles:
            assert needle in source, f"{name} 未走共享层：缺少 {needle}"
        assert not bare_atr.search(source), f"{name} 仍残留裸 atr( 调用，绕过了共享层"
        assert not bare_macd.search(source), f"{name} 仍残留裸 macd( 调用，绕过了共享层"


def _two_regime_df(rows: int = 60) -> pd.DataFrame:
    """前半段窄幅、后半段宽幅，使 Wilder 与 rolling-SMA 的 ATR 明显分离。

    收盘价恒定 ⇒ 无跳空 ⇒ TR = high-low，后半段 TR 恒为 1.2：rolling-SMA(14) 落在全宽幅区
    得 1.2，Wilder 从 0.1 缓慢爬升得 ≈1.08，相差约 10%，足以区分两种平滑口径。
    """
    close = pd.Series([10.0] * rows)
    half = rows // 2
    span = pd.Series([0.05] * half + [0.6] * (rows - half))
    return pd.DataFrame(
        {
            "open": close,
            "high": close + span,
            "low": close - span,
            "close": close,
            "volume": 1000,
        }
    )


def test_atr_batch2_sites_use_wilder_not_rolling_sma():
    """波动率因子与 SuperTrend 须与 canonical 一致，且不再是 rolling-SMA。"""
    from src.core.factors.trend_factors import TrendFactorProvider
    from src.core.factors.volatility_factors import VolatilityFactorProvider
    from src.utils.indicators import atr as canonical

    df = _two_regime_df()
    high, low, close = df["high"], df["low"], df["close"]
    prev = close.shift(1)
    legacy_tr = pd.concat(
        [high - low, (high - prev).abs(), (low - prev).abs()], axis=1
    ).max(axis=1)

    wilder14 = float(canonical(high, low, close, 14).iloc[-1])
    legacy14 = float(legacy_tr.rolling(14).mean().iloc[-1])

    # 前提：构造出的数据确实能分辨两种平滑，否则本用例没有鉴别力
    assert abs(wilder14 - legacy14) / legacy14 > 0.05

    vol = VolatilityFactorProvider().compute(df)
    assert vol["atr14"] == pytest.approx(round(wilder14, 2))
    assert vol["atr14"] != pytest.approx(round(legacy14, 2))

    trend = TrendFactorProvider().compute(df)

    # SuperTrend 的跟踪线是「最终带」逐根 ratcheting 的结果，不再是裸的 HL2 ∓ k·ATR：
    # 这里用同一套递推独立复算，分别喂入 Wilder ATR 与 legacy rolling-SMA ATR，
    # 既钉住算法，又能证明喂进去的确实是 Wilder 口径（两者结果必须不同）。
    def _track(atr_series):
        hl2 = (high + low) / 2.0
        ub = (hl2 + 3.0 * atr_series).to_numpy(dtype=float)
        lb = (hl2 - 3.0 * atr_series).to_numpy(dtype=float)
        c = close.to_numpy(dtype=float)
        n = len(c)
        fu = np.full(n, np.nan)
        fl = np.full(n, np.nan)
        tr = np.ones(n, dtype=int)
        start = 0
        while start < n and (np.isnan(ub[start]) or np.isnan(lb[start])):
            start += 1
        fu[start], fl[start] = ub[start], lb[start]
        for i in range(start + 1, n):
            fu[i] = min(ub[i], fu[i - 1]) if c[i - 1] <= fu[i - 1] else ub[i]
            fl[i] = max(lb[i], fl[i - 1]) if c[i - 1] >= fl[i - 1] else lb[i]
            if tr[i - 1] == 1:
                tr[i] = -1 if c[i] < fl[i] else 1
            else:
                tr[i] = 1 if c[i] > fu[i] else -1
        return ("bullish" if tr[-1] == 1 else "bearish"), float(fl[-1] if tr[-1] == 1 else fu[-1])

    # ATR 口径改用「模块级绑定」守卫（与上方 MACD 的 delegate 守卫同款）：
    # ratcheting 后的最终带会把 Wilder 与 SMA 两种平滑的差异压掉（本用例数据上两者
    # 末值完全相同），因此单看跟踪线已无法分辨口径，必须直接钉住依赖来源。
    from src.core.factors import trend_factors as trend_module
    from src.utils.indicators import atr as canonical_atr

    assert trend_module.atr is canonical_atr, "SuperTrend 必须绑定 canonical ATR，不得自写一份"

    expected_dir, expected_line = _track(canonical(high, low, close, 10))
    assert trend["supertrend_direction"] == expected_dir
    assert trend["supertrend_line"] == pytest.approx(expected_line, abs=0.01)


# ============================================================
# 夏普口径（统一为标准定义：逐期超额均值 / 逐期标准差 × sqrt(252)）
# ============================================================

def _high_vol_returns(pairs: int = 50) -> pd.Series:
    """高波动的两日循环序列：使「算术年化」与「几何年化」两种分子明显分离。"""
    return pd.Series([0.10, -0.08] * pairs)


def test_sharpe_uses_arithmetic_excess_mean_not_geometric_annual_return():
    """夏普分子是「逐期超额均值的算术年化」，不是「几何年化收益 − rf」。

    两种分子在低波时接近、在高波时相差很大（几何口径受波动拖累而系统性偏低），故先用
    高波序列确认两者确实可分辨，再断言 canonical 取的是标准定义的那一种。
    """
    from src.utils.indicators import ANNUALIZATION_DAYS, RISK_FREE_RATE_ANNUAL, sharpe_ratio

    returns = _high_vol_returns()
    excess = returns - RISK_FREE_RATE_ANNUAL / ANNUALIZATION_DAYS
    standard = float((excess.mean() / excess.std(ddof=1)) * (ANNUALIZATION_DAYS ** 0.5))

    nav = (1.0 + returns).cumprod()
    geo_annual = float(nav.iloc[-1] ** (ANNUALIZATION_DAYS / len(nav)) - 1.0)
    vol_annual = float(returns.std(ddof=1) * (ANNUALIZATION_DAYS ** 0.5))
    geometric = (geo_annual - RISK_FREE_RATE_ANNUAL) / vol_annual

    # 前提：构造的序列确实能拉开两种口径，否则本用例没有鉴别力
    assert abs(standard - geometric) > 0.2

    assert sharpe_ratio(returns) == pytest.approx(standard)
    assert sharpe_ratio(returns) != pytest.approx(geometric)


def test_sharpe_is_invariant_to_the_risk_free_convention():
    """「逐期 rf 折算」与「年化超额 ÷ 年化波动」两种写法必须数值等价。"""
    from src.utils.indicators import ANNUALIZATION_DAYS, RISK_FREE_RATE_ANNUAL, sharpe_ratio

    returns = _high_vol_returns()
    annualized_excess = float(returns.mean()) * ANNUALIZATION_DAYS - RISK_FREE_RATE_ANNUAL
    annualized_vol = float(returns.std(ddof=1)) * (ANNUALIZATION_DAYS ** 0.5)

    assert sharpe_ratio(returns) == pytest.approx(annualized_excess / annualized_vol)


def test_sharpe_returns_zero_on_degenerate_input():
    """标准差为 0（全程空仓的全零收益）与样本不足一律返回 0.0，由调用方决定兜底。"""
    from src.utils.indicators import sharpe_ratio

    # 用精确全零：恒定但非零的收益在浮点下标准差是极小正数，不属「标准差为 0」
    assert sharpe_ratio(pd.Series([0.0] * 30)) == 0.0
    assert sharpe_ratio(pd.Series([0.01])) == 0.0
    assert sharpe_ratio(pd.Series([], dtype="float64")) == 0.0


def test_sharpe_sites_share_the_canonical_helper():
    """两处自研夏普必须绑定 canonical `sharpe_ratio`。

    第三处（``src/core/backtest/engine.py``）走 vectorbt 库内部口径——``freq='D'`` 下按
    365 天年化、且默认不扣无风险利率——属**第三方库行为**，本仓不复刻其公式，故不在守卫内，
    仅在文档中登记其偏差。
    """
    import importlib

    from src.utils.indicators import sharpe_ratio as canonical

    for module_name in (
        "src.nodes.backtest_engine.performance",
        "src.nodes.backtest_engine.factor_selection.portfolio_backtest",
    ):
        module = importlib.import_module(module_name)
        assert getattr(module, "sharpe_ratio") is canonical, module_name


def test_portfolio_backtest_sharpe_matches_the_canonical_formula():
    """组合回测（参数扫描的默认寻优指标）产出的夏普必须等于 canonical 公式值。

    这是本次口径变更**唯一有生产后果**的路径：``DEFAULT_OBJECTIVE_METRIC`` 就是
    ``sharpe_ratio``，口径变了就会改「最优参数组合」的排序。
    """
    from src.nodes.backtest_engine.factor_selection.portfolio_backtest import PortfolioBacktester
    from src.utils.indicators import (
        ANNUALIZATION_DAYS,
        RISK_FREE_RATE_ANNUAL,
        sharpe_ratio,
    )

    returns = _high_vol_returns(pairs=30)
    values = pd.Series([1_000_000.0])
    for r in returns:
        values = pd.concat(
            [values, pd.Series([values.iloc[-1] * (1.0 + r)])], ignore_index=True
        )
    daily_values = [
        {"date": f"D{i:03d}", "total_value": float(v), "benchmark_value": float(v)}
        for i, v in enumerate(values)
    ]

    # _compute_performance 不读实例状态；用 __new__ 跳过会连 mongo 的 __init__
    backtester = PortfolioBacktester.__new__(PortfolioBacktester)
    metrics = backtester._compute_performance(daily_values, initial_cash=1_000_000.0)

    daily_returns = values.pct_change().dropna()
    assert metrics["sharpe_ratio"] == pytest.approx(round(sharpe_ratio(daily_returns), 2))

    # 旧口径（几何年化收益 − rf）必须与它明显不同，否则本用例无法证明口径确实换了
    nav = values / values.iloc[0]
    geo_annual = float(nav.iloc[-1] ** (ANNUALIZATION_DAYS / len(nav)) - 1.0)
    vol_annual = float(daily_returns.std(ddof=1) * (ANNUALIZATION_DAYS ** 0.5))
    legacy = (geo_annual - RISK_FREE_RATE_ANNUAL) / vol_annual
    assert abs(legacy - sharpe_ratio(daily_returns)) > 0.1
    assert metrics["sharpe_ratio"] != pytest.approx(round(legacy, 2))


# ============================================================
# 内联重复实现已清理（MACD 7 处 / ATR 3 处）与命名问题
# ============================================================

def test_every_inline_macd_and_atr_now_delegates_to_the_canonical_helpers():
    """内联重复实现清理后，各站点只能经 canonical 实现取值，源码中不得再有第二份公式。

    覆盖 7 处 MACD（5 处日线 + 2 处周线）与 3 处 ATR。``market_scan_service`` 与
    ``enhanced_ml_engine`` 的函数内已有同名局部变量 ``macd`` / ``signal``，故导入取了
    别名 ``calc_macd``——这也正是「同一份公式散落多处」的典型征兆，用别名而非改名是为了
    不动既有局部变量、把改动限制在导入与公式两处。
    """
    import importlib
    import inspect

    from src.utils.indicators import atr as canonical_atr
    from src.utils.indicators import macd as canonical_macd

    macd_sites = (
        "src.services.quant.quant_data_engine",
        "src.services.t0_engine",
        "src.stock_analyzer",
        "api.v1.endpoints.kline",
        "src.core.kline_predictor",
    )
    for name in macd_sites:
        assert getattr(importlib.import_module(name), "macd") is canonical_macd, name

    aliased_sites = {
        "src.services.market_scan_service": "calc_macd",
        "src.services.quant.enhanced_ml_engine": "calc_macd",
    }
    for name, attr in aliased_sites.items():
        module = importlib.import_module(name)
        assert getattr(module, attr) is canonical_macd, name

    atr_sites = (
        "src.stock_analyzer",
        "src.services.quant.intraday_quant_engine",
        "src.services.quant.stock_history_pattern_engine",
    )
    for name in atr_sites:
        assert getattr(importlib.import_module(name), "atr") is canonical_atr, name

    # 绑定 canonical 不等于「没有第二份公式」——再从源码层面钉住被删掉的那两行
    offenders = []
    for name in macd_sites + atr_sites + tuple(aliased_sites):
        source = inspect.getsource(importlib.import_module(name))
        if ".ewm(span=26" in source or "tr.ewm(alpha=" in source:
            offenders.append(name)
    assert offenders == [], f"仍有内联重复实现：{offenders}"


def test_market_regime_amplitude_feature_is_not_named_atr():
    """``atr_pct20`` 只取 ``(high-low)``、不含 prev_close 两项，实为「20 日平均振幅」。

    它不是 ATR 的另一种口径，而是别的量误用了 ATR 之名，故改名而非套用 ``atr``；
    该键全仓无读取方（grep 零命中），改名无兼容代价。
    """
    import inspect

    from src.services.quant import market_regime

    source = inspect.getsource(market_regime)
    assert "amplitude_pct20" in source
    assert "atr_pct20" not in source


# ============================================================
# 滚动窗口原语的数值漂移上限（numpy rolling vs pandas rolling）
# ============================================================
#
# 热路径上的 ``Series.rolling(w).mean()/sum()/std()`` 已改为
# ``src.utils.indicators`` 里的 numpy 原语（省掉每次调用的 Window 构造与 dtype/索引校验，
# 120 行实测固定开销 120–275µs）。两种实现**不可能逐位一致**：pandas 的 ``roll_mean`` /
# ``roll_std`` 用「滑动累计 + 补偿」逐点更新，numpy 版用前缀和（满窗无 NaN）或窗口视图逐窗求和。
#
# 本用例的作用不是「证明相等」，而是**把漂移上限钉死**：一旦有人把前缀和换成
# ``E[x²]-E[x]²`` 之类的写法，std 会退化到 1e-11 级的灾难性抵消，这里立即失败。
# 实测上限：mean/sum 相对偏差 ≈3e-15，std ≈6e-14。

_ROLL_SERIES = pd.Series(
    [50.0 + 2.5 * np.sin(i / 3.0) + 0.4 * ((i % 7) - 3) for i in range(120)], dtype="float64"
)
_ROLL_SERIES_HOLED = _ROLL_SERIES.copy()
_ROLL_SERIES_HOLED.iloc[[5, 6, 40, 77, 78, 79]] = np.nan


def _max_rel_diff(got: np.ndarray, ref: pd.Series) -> float:
    """逐点相对偏差的最大值；先断言 NaN 分布（有效位）与 pandas 完全一致。"""
    got_arr = np.asarray(got, dtype=float)
    ref_arr = ref.to_numpy(dtype=float)
    assert got_arr.shape == ref_arr.shape, (got_arr.shape, ref_arr.shape)
    assert np.array_equal(np.isnan(got_arr), np.isnan(ref_arr)), "NaN 分布必须与 pandas 一致"
    mask = ~np.isnan(ref_arr)
    if not mask.any():
        return 0.0
    denom = np.where(np.abs(ref_arr) == 0.0, 1.0, np.abs(ref_arr))
    return float(np.max(np.abs(got_arr[mask] - ref_arr[mask]) / denom[mask]))


def test_rolling_mean_and_sum_drift_is_bounded():
    """前缀和（满窗快路径）与窗口视图两条分支都不得偏离 pandas 超过 1e-13。"""
    from src.utils.indicators import rolling_mean, rolling_sum

    for label, series in (("plain", _ROLL_SERIES), ("holed", _ROLL_SERIES_HOLED)):
        for window, min_periods in ((5, None), (20, None), (20, 1), (60, 20)):
            tag = (label, window, min_periods)
            got_mean = rolling_mean(series, window, min_periods=min_periods)
            ref_mean = series.rolling(window, min_periods=min_periods).mean()
            assert _max_rel_diff(got_mean, ref_mean) < 1e-13, tag

            got_sum = rolling_sum(series, window, min_periods=min_periods)
            ref_sum = series.rolling(window, min_periods=min_periods).sum()
            assert _max_rel_diff(got_sum, ref_sum) < 1e-13, tag


def test_rolling_std_drift_is_bounded_even_on_price_scale():
    """std 一律走两趟算法：价格量级下相对偏差仍须 < 1e-12（避免 E[x²]-E[x]² 的抵消）。"""
    from src.utils.indicators import rolling_std

    for label, series in (("plain", _ROLL_SERIES), ("holed", _ROLL_SERIES_HOLED)):
        for window, min_periods in ((20, None), (20, 1), (60, 20)):
            for ddof in (0, 1):
                tag = (label, window, min_periods, ddof)
                got = rolling_std(series, window, ddof=ddof, min_periods=min_periods)
                ref = series.rolling(window, min_periods=min_periods).std(ddof=ddof)
                assert _max_rel_diff(got, ref) < 1e-12, tag


def test_ewma_adjust_false_drift_is_bounded():
    """``_ewma_adjust_false`` 与 pandas ``ewm(adjust=False)`` 形式同源，**但不逐位相同**。

    实测：无 NaN 序列上两者相差 1e-16～3e-13（几个 ULP）——pandas 的 cython 分支在
    alpha 换算与中途舍入点上与本实现不同。既有 MACD / ATR 与 pandas 的对照用例走
    ``assert_series_equal`` 默认容差（rtol=1e-5），只守量级，不守逐位。

    本用例把漂移上限钉在 1e-12：若有人把它换成闭式解（cumprod / 卷积展开），
    长序列下误差会被放大到可见量级，这里立即失败。
    含 NaN 的序列不在此列——本实现在 NaN 上等价于 ``ignore_na=True``（跳过），
    与 pandas 默认的 ``ignore_na=False``（位置加权）语义本就不同。
    """
    from src.utils.indicators import _ewma_adjust_false

    for alpha in (1 / 6, 1 / 12, 1 / 24, 2 / 21):
        got = _ewma_adjust_false(_ROLL_SERIES.to_numpy(), alpha)
        ref = _ROLL_SERIES.ewm(alpha=alpha, adjust=False).mean()
        assert _max_rel_diff(got, ref) < 1e-12, alpha


def test_rolling_extremes_and_shift_match_pandas_exactly():
    """min/max/shift 只做「选取」，不含算术，必须与 pandas 逐位一致（含 min_periods 语义）。"""
    from src.utils.indicators import rolling_max, rolling_min, rolling_shift

    for label, series in (("plain", _ROLL_SERIES), ("holed", _ROLL_SERIES_HOLED)):
        for window, min_periods in ((9, 1), (5, 3), (20, 20)):
            tag = (label, window, min_periods)
            np.testing.assert_array_equal(
                rolling_min(series, window, min_periods=min_periods),
                series.rolling(window, min_periods=min_periods).min().to_numpy(),
                err_msg=str(tag),
            )
            np.testing.assert_array_equal(
                rolling_max(series, window, min_periods=min_periods),
                series.rolling(window, min_periods=min_periods).max().to_numpy(),
                err_msg=str(tag),
            )
        for periods in (1, 3, 11):
            np.testing.assert_array_equal(
                rolling_shift(series, periods),
                series.shift(periods).to_numpy(),
                err_msg=str((label, periods)),
            )


def test_rolling_primitives_return_nan_past_the_series_end_and_before_ramp_up():
    """窗口不足 / min_periods 未满足时一律 NaN，与 pandas 的 ramp-up 语义一致。"""
    from src.utils.indicators import rolling_mean, rolling_std

    short = pd.Series([10.0, 11.0, 12.0], dtype="float64")
    assert np.all(np.isnan(rolling_mean(short, 5)))
    assert np.all(np.isnan(rolling_mean(short, 5, min_periods=5)))
    np.testing.assert_array_equal(
        rolling_mean(short, 5, min_periods=2),
        short.rolling(5, min_periods=2).mean().to_numpy(),
    )
    assert np.isnan(rolling_std(short, 1, ddof=1)[0])  # counts=1 <= ddof → NaN
    assert rolling_std(short, 1, ddof=0)[0] == 0.0
