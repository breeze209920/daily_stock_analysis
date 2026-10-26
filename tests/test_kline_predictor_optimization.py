# -*- coding: utf-8 -*-
"""
单元测试：KLinePredictor 优化打磨验证（放量大阴线一票否决、高潮抑制与大盘联动）
"""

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
