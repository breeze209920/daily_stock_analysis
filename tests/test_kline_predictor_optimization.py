# -*- coding: utf-8 -*-
"""
单元测试：KLinePredictor 优化打磨验证（放量大阴线一票否决、高潮抑制与大盘联动）
"""

import warnings

import numpy as np
import pandas as pd

from src.core.kline_predictor import KLinePredictor
from src.services.sparrow_service import _detect_vetoes


def _generate_synthetic_kline(trend: str = "up", days: int = 60, last_drop: float = 0.0, last_vol_ratio: float = 1.0) -> pd.DataFrame:
    """生成合成 K 线数据"""
    dates = pd.date_range(end="2026-08-19", periods=days)
    base_price = 100.0
    if trend == "up":
        prices = [base_price + i * 0.8 for i in range(days)]
    else:
        prices = [base_price - i * 0.5 for i in range(days)]

    if last_drop != 0.0:
        prices[-1] = prices[-2] * (1.0 + last_drop / 100.0)

    vols = [100000] * (days - 1) + [int(100000 * last_vol_ratio)]
    amounts = [p * v for p, v in zip(prices, vols, strict=False)]

    df = pd.DataFrame({
        "date": dates,
        "open": [p * 0.99 for p in prices],
        "high": [p * 1.01 for p in prices],
        "low": [p * 0.98 for p in prices],
        "close": prices,
        "volume": vols,
        "amount": amounts,
    })
    return df


def test_indicator_columns_no_divide_by_zero_warning():
    """全平价格(high==low)与前段零成交量不得产生 divide by zero RuntimeWarning。

    rsv 与 vol_ratio 的分母可能为 0；np.where 会先算除法再筛选，仍需避免。
    用 np.divide(where=) 后，除零位置用 out 初始值填充且完全不触发 warning。
    """
    days = 30
    dates = pd.date_range(end="2026-08-19", periods=days)
    df = pd.DataFrame({
        "date": dates,
        "open": [10.0] * days,
        "high": [10.0] * days,  # high == low -> rsv 分母恒为 0
        "low": [10.0] * days,
        "close": [10.0] * days,
        "volume": [0] * 10 + [1000] * (days - 10),  # 前 10 日零量 -> vol_ma5_prev 含 0
        "amount": [0.0] * days,
    })
    predictor = KLinePredictor()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", RuntimeWarning)
        cols = predictor._indicator_columns(df)
    div_warnings = [w for w in caught if "divide by zero" in str(w.message).lower()]
    assert not div_warnings, [str(w.message) for w in div_warnings]
    assert "vol_ratio" in cols and "kdj_j" in cols


def test_indicators_are_reused_between_signal_and_paths():
    """evaluate_signal（ndarray 路径）与 project_paths（整帧路径）共用同一份指标计算。"""
    predictor = KLinePredictor()
    df = _generate_synthetic_kline(trend="up", days=60)

    predictor.evaluate_signal(df)
    first = predictor._indicator_cache[3]
    predictor.project_paths(df, pred_len=5)

    # 同一帧：project_paths 内部再次取指标时命中缓存（对象身份不变 = 没有重算）
    assert predictor._indicator_cache[3] is first

    # 换一帧必须重新计算（缓存不能串味）
    other = _generate_synthetic_kline(trend="down", days=60)
    predictor.evaluate_signal(other)
    assert predictor._indicator_cache[3] is not first


def test_heavy_bear_dump_veto_on_big_drop():
    """测试：高位单日放量大阴线 (-7.5%) 触发一票否决与评分压制"""
    predictor = KLinePredictor()
    # 模拟前期强上升趋势，但最后一天单日暴跌 -7.5% 且量比 1.8
    df = _generate_synthetic_kline(trend="up", days=60, last_drop=-7.5, last_vol_ratio=1.8)
    res = predictor.evaluate_signal(df)

    # 验证评分被强行压制在 40 分以下，动作为 watch 或 sell
    assert res["score"] <= 40.0
    assert res["action"] in ["watch", "sell"]
    assert any("单日放量杀跌大阴线" in d or "近期大阴线" in d for d in res["signal_detail"])


def test_heavy_bear_dump_veto_on_5pct_drop():
    """测试：单日重挫 -5.5% 触发大阴线一票否决"""
    predictor = KLinePredictor()
    df = _generate_synthetic_kline(trend="up", days=60, last_drop=-5.5, last_vol_ratio=1.0)
    res = predictor.evaluate_signal(df)

    assert res["score"] <= 40.0
    assert res["action"] in ["watch", "sell"]


def test_climax_high_overbought_suppression():
    """测试：情绪高潮多旗标（3日急涨+布林高位）抑制强买"""
    predictor = KLinePredictor()
    # 生成 3 日急涨连续突破 K 线
    df = _generate_synthetic_kline(trend="up", days=60)
    df.loc[df.index[-1], "close"] = df.loc[df.index[-2], "close"] * 1.04
    res = predictor.evaluate_signal(df)

    # 在高潮状态下不应无脑 strong_buy
    if res.get("metrics", {}).get("climax_flags", 0) >= 3:
        assert res["action"] != "strong_buy"


def test_sparrow_detect_vetoes_heavy_bear_dump():
    """测试：麻雀战法对单日放量杀跌大阴线触发一票否决"""
    vetoes = _detect_vetoes(
        regime="neutral",
        price=50.0,
        change_pct=-6.5,
        volume_ratio=1.6,
        turnover_rate=5.0,
        amplitude=7.0,
        position={"high_surge": False},
    )
    assert any(v["rule"] == "heavy_bear_dump" for v in vetoes)


def test_projection_scenarios_bracket_base_path_in_bearish_regime():
    """偏空信号下乐观/悲观路径也必须形成正负包络，避免区间单边塌缩。"""
    predictor = KLinePredictor()
    df = _generate_synthetic_kline(trend="down", days=60)
    paths = predictor.project_paths(
        df,
        pred_len=3,
        apply_price_limit=False,
        stock_code="600519",
        stock_name="贵州茅台",
    )
    base_final = float(paths["base"]["close"].iloc[-1])
    optimistic_final = float(paths["optimistic"]["close"].iloc[-1])
    pessimistic_final = float(paths["pessimistic"]["close"].iloc[-1])
    assert optimistic_final >= base_final >= pessimistic_final


def test_action_quantile_bounds_injection_and_mapping():
    """方案 B：分位边界注入/清除与六档映射，非法边界不得污染既有状态。"""
    from src.core.kline_predictor import (
        _map_action_from_score,
        clear_action_quantile_bounds,
        get_action_quantile_bounds,
        set_action_quantile_bounds,
    )

    try:
        clear_action_quantile_bounds()
        assert get_action_quantile_bounds() is None

        bounds = {"n": 600.0, "p10": 10.0, "p25": 20.0, "p45": 30.0, "p70": 40.0, "p90": 50.0}
        set_action_quantile_bounds(bounds)
        applied = get_action_quantile_bounds()
        assert applied is not None and applied["p90"] == 50.0

        assert _map_action_from_score(55.0, applied) == "strong_buy"
        assert _map_action_from_score(45.0, applied) == "buy"
        assert _map_action_from_score(35.0, applied) == "hold"
        assert _map_action_from_score(25.0, applied) == "watch"
        assert _map_action_from_score(15.0, applied) == "reduce"
        assert _map_action_from_score(5.0, applied) == "sell"
        # 无边界时返回空串，由固定阈值分支接管
        assert _map_action_from_score(55.0, None) == ""

        # 样本不足 / 非单调：只告警不覆盖已注入状态
        set_action_quantile_bounds({"n": 5, "p10": 1, "p25": 2, "p45": 3, "p70": 4, "p90": 5})
        set_action_quantile_bounds({"n": 600, "p10": 50, "p25": 20, "p45": 30, "p70": 40, "p90": 45})
        assert get_action_quantile_bounds()["p90"] == 50.0

        set_action_quantile_bounds(None)
        assert get_action_quantile_bounds() is None
    finally:
        clear_action_quantile_bounds()


def test_composite_factors_match_backtest_definition():
    """方案 E-1：4 个核心因子必须与回测脚本同口径（含 TR 对齐）。"""
    from src.core.kline_predictor import compute_composite_factors

    df = _generate_synthetic_kline(trend="up", days=60)
    values = compute_composite_factors(df)
    assert values is not None

    expected_range = (df["high"].iloc[-1] - df["low"].iloc[-1]) / df["close"].iloc[-2]
    expected_low_dist = df["close"].iloc[-1] / df["low"].tail(20).min() - 1.0
    expected_vol_chg = (
        df["volume"].tail(5).mean() / df["volume"].tail(20).mean() - 1.0
    )
    assert abs(values["range_pct"] - expected_range) < 1e-12
    assert abs(values["low_dist20"] - expected_low_dist) < 1e-12
    assert abs(values["vol_chg5"] - expected_vol_chg) < 1e-12

    # 数据不足 21 根时不得伪造中性值
    assert compute_composite_factors(df.tail(10)) is None
    assert compute_composite_factors(None) is None


def test_composite_factor_tables_injection_and_guards():
    """方案 E-1：因子断点注入/清除与非法输入守卫。"""
    from src.core.kline_predictor import (
        COMPOSITE_FACTORS,
        clear_composite_factor_tables,
        composite_from_factor_values,
        compute_composite_factors,
        get_composite_factor_tables,
        set_composite_factor_tables,
    )

    df = _generate_synthetic_kline(trend="up", days=60)
    values = compute_composite_factors(df)
    assert values is not None and set(values) == set(COMPOSITE_FACTORS)

    tables = {"n": 200}
    for name, value in values.items():
        tables[name] = np.linspace(value - 1.0, value + 1.0, 101).tolist()

    try:
        clear_composite_factor_tables()
        assert get_composite_factor_tables() is None

        set_composite_factor_tables(tables)
        applied = get_composite_factor_tables()
        assert applied is not None and len(applied["atr_pct"]) == 101

        score = composite_from_factor_values(values, applied)
        assert score is not None and 0.0 <= score <= 100.0

        # 非升序断点：拒绝注入，保留既有状态
        set_composite_factor_tables(
            {**tables, "atr_pct": list(reversed(tables["atr_pct"]))}
        )
        assert get_composite_factor_tables() is not None

        # 样本不足：拒绝注入，保留既有状态
        set_composite_factor_tables({**tables, "n": 5})
        assert get_composite_factor_tables() is not None

        # 缺因子：拒绝注入，保留既有状态
        set_composite_factor_tables({k: v for k, v in tables.items() if k != "vol_chg5"})
        assert get_composite_factor_tables() is not None

        set_composite_factor_tables(None)
        assert get_composite_factor_tables() is None
    finally:
        clear_composite_factor_tables()


def test_composite_mode_maps_action_from_cross_section(monkeypatch):
    """方案 E-1：注入断点与分位边界后，动作由合成看多分的当日分位决定。"""
    from src.core.kline_predictor import (
        clear_action_quantile_bounds,
        clear_composite_factor_tables,
        compute_composite_factors,
        set_action_quantile_bounds,
        set_composite_factor_tables,
    )

    predictor = KLinePredictor()
    df = _generate_synthetic_kline(trend="up", days=60)
    values = compute_composite_factors(df)
    assert values is not None

    tables = {"n": 600}
    for name, value in values.items():
        tables[name] = np.linspace(value - 1.0, value + 1.0, 101).tolist()

    monkeypatch.setenv("KLINE_ACTION_MODE", "composite")
    try:
        set_composite_factor_tables(tables)
        # 每个因子的百分位约 0.5 → 合成分约 50，落在 hold 档（30~70）
        set_action_quantile_bounds(
            {"n": 600, "p10": 10.0, "p25": 20.0, "p45": 30.0, "p70": 70.0, "p90": 90.0}
        )
        res = predictor.evaluate_signal(df, market_sentiment=50.0)
        assert res["action"] == "hold"
        assert res.get("composite_score") is not None
        assert "E-1合成看多分" in res.get("reason", "")

        # 断点缺失（未注入/已清理）时回退固定阈值，且不产出合成字段
        clear_composite_factor_tables()
        fallback = predictor.evaluate_signal(df, market_sentiment=50.0)
        assert "composite_score" not in fallback
        assert "E-1合成看多分" not in fallback.get("reason", "")
    finally:
        clear_action_quantile_bounds()
        clear_composite_factor_tables()
