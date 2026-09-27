# -*- coding: utf-8 -*-
"""换手率五类实战情形与量比×换手交叉判定测试。"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import numpy as np
import pandas as pd

from src.stock_analyzer import StockTrendAnalyzer, TurnoverStatus


def _df(n: int, closes: np.ndarray) -> pd.DataFrame:
    dates = pd.bdate_range(end="2026-08-05", periods=n)
    return pd.DataFrame({
        "date": dates,
        "open": closes * 0.995,
        "high": closes * 1.01,
        "low": closes * 0.99,
        "close": closes,
        "volume": np.full(n, 1e6),
    })


def _flat_df(n: int = 70) -> pd.DataFrame:
    """平稳基线：价格位置约 0.5，量能正常。"""
    return _df(n, np.full(n, 20.0))


def _low_position_df(n: int = 70) -> pd.DataFrame:
    """末段下探至区间低位（price_position_120 ≈ 0）。"""
    closes = np.concatenate([np.full(n - 10, 25.0), np.linspace(25.0, 10.0, 10)])
    return _df(n, closes)


def _high_position_df(n: int = 70) -> pd.DataFrame:
    """末段上攻至区间高位（price_position_120 ≈ 1）。"""
    closes = np.concatenate([np.full(n - 10, 10.0), np.linspace(10.0, 30.0, 10)])
    return _df(n, closes)


def _analyze(df, turnover=None, volume_ratio=None):
    return StockTrendAnalyzer().analyze(
        df, "600000", current_turnover=turnover, volume_ratio=volume_ratio
    )


def _turnover(result):
    assert result.turnover_result is not None
    return result.turnover_result


def test_low_position_3_to_5_pct_is_accumulation_stage() -> None:
    """情形1：3-5% 换手 + 低位 → 主力吸筹初期。"""
    result = _analyze(_low_position_df(), turnover=4.0)
    t = _turnover(result)
    assert t.status == TurnoverStatus.MEDIUM
    assert "吸筹" in t.scenario
    assert "分批低吸" in t.action_advice


def test_low_position_8_to_15_pct_is_heavy_entry_without_chasing() -> None:
    """情形2：8-15% 换手 + 低位 → 主力大举进场，不宜重仓追高。"""
    result = _analyze(_low_position_df(), turnover=10.0)
    t = _turnover(result)
    assert t.status == TurnoverStatus.HIGH
    assert "主力吸筹" in t.scenario
    assert "不宜重仓追高" in t.action_advice


def test_low_position_over_15_pct_warns_overheat() -> None:
    """情形2边界：15-25% 换手 + 低位 → 过热，控制节奏。"""
    result = _analyze(_low_position_df(), turnover=18.0)
    t = _turnover(result)
    assert t.status == TurnoverStatus.HIGH
    assert "控制节奏" in t.action_advice


def test_high_position_over_25_pct_with_big_bearish_is_top_signal() -> None:
    """情形3：高位 + >25% 换手 + 大阴线 → 见顶信号。"""
    df = _high_position_df()
    # 末三根：反弹阳线 → 小阴线 → 大阴线（避免吞没/三连阴干扰）
    df.iloc[-3, df.columns.get_loc("open")] = 29.0
    df.iloc[-3, df.columns.get_loc("close")] = 30.0
    df.iloc[-2, df.columns.get_loc("open")] = 30.5
    df.iloc[-2, df.columns.get_loc("close")] = 29.5
    df.iloc[-1, df.columns.get_loc("open")] = 31.0
    df.iloc[-1, df.columns.get_loc("close")] = 28.2
    df.iloc[-1, df.columns.get_loc("high")] = 31.3
    df.iloc[-1, df.columns.get_loc("low")] = 27.9
    result = _analyze(df, turnover=30.0)
    t = _turnover(result)
    assert t.status == TurnoverStatus.ULTRA_HIGH
    assert result.candle_pattern == "大阴线"
    assert "见顶" in t.scenario
    assert "宁可错过不可做错" in t.action_advice


def test_high_position_over_25_pct_heavy_volume_down_confirms_distribution() -> None:
    """情形3：高位 + >25% 换手 + 放量下跌（无大阴线）→ 出货确认。"""
    df = _high_position_df()
    df.iloc[-2, df.columns.get_loc("close")] = 30.4
    df.iloc[-1, df.columns.get_loc("open")] = 30.5
    df.iloc[-1, df.columns.get_loc("close")] = 30.0
    df.iloc[-1, df.columns.get_loc("high")] = 30.8
    df.iloc[-1, df.columns.get_loc("low")] = 29.8
    df.iloc[-1, df.columns.get_loc("volume")] = 6e6
    result = _analyze(df, turnover=30.0)
    t = _turnover(result)
    assert t.status == TurnoverStatus.ULTRA_HIGH
    assert "出货确认" in t.scenario


def test_over_50_pct_is_panic_exit() -> None:
    """情形4：>50% 换手 → 恐慌出逃，果断卖出。"""
    result = _analyze(_high_position_df(), turnover=60.0, volume_ratio=3.0)
    t = _turnover(result)
    assert t.status == TurnoverStatus.PANIC
    assert "主力出逃" in t.scenario
    assert "果断卖出" in t.action_advice


def _mock_listing_days(monkeypatch, days):
    """固定「上市以来第几个交易日」（次新判定与新股系统同源，按真实上市日算）。

    mock 掉可避免依赖本机 data/warehouse.duckdb 的上市日辅助表是否覆盖被测 code。
    days=None 表示上市日不可得（辅助表缺失 / 名录里查无该股）。
    """
    monkeypatch.setattr(StockTrendAnalyzer, "_listed_trading_days",
                        lambda self, code: days)


def test_recently_listed_high_turnover_is_opening_board_gamble(monkeypatch) -> None:
    """情形5：次新（上市不足60个交易日）+ 50% 换手 → 开板博弈。"""
    _mock_listing_days(monkeypatch, 40)
    result = _analyze(_flat_df(n=40), turnover=50.0)
    t = _turnover(result)
    assert "次新开板" in t.scenario
    assert "及时离场" in t.action_advice


def test_recently_listed_20_pct_turnover_is_still_opening_board_phase(monkeypatch) -> None:
    """情形5：次新 + 20% 换手维持 → 仍在开板观察期。"""
    _mock_listing_days(monkeypatch, 40)
    result = _analyze(_flat_df(n=40), turnover=22.0)
    t = _turnover(result)
    assert "次新开板" in t.scenario


def test_recently_listed_uses_listing_days_not_df_length(monkeypatch) -> None:
    """按真实上市交易日数判定：不足 60 个交易日即判次新，与 df 长度无关。"""
    _mock_listing_days(monkeypatch, 40)
    result = _analyze(_flat_df(n=70), turnover=55.0)  # df 有 70 根，单看长度不构成次新
    t = _turnover(result)
    assert "次新开板" in t.scenario


def test_not_recently_listed_even_if_df_is_short(monkeypatch) -> None:
    """上市交易日数 >= 60 时即便 df 很短也不判次新（不再用 df 长度代理）。"""
    _mock_listing_days(monkeypatch, 250)
    result = _analyze(_flat_df(n=40), turnover=55.0)  # df 仅 40 根
    t = _turnover(result)
    assert "次新开板" not in t.scenario
    assert "主力出逃" in t.scenario


def test_listing_date_unknown_is_not_recently_listed(monkeypatch) -> None:
    """上市日不可得时不判次新：此前会退回「仓库 K 线根数」，把只入库少量 K 线的老股误判成次新。"""
    _mock_listing_days(monkeypatch, None)
    result = _analyze(_flat_df(n=40), turnover=55.0)
    t = _turnover(result)
    assert "次新开板" not in t.scenario


def test_cross_rule_3_low_position_strong_volume_accumulation() -> None:
    """量比×换手铁律三（低位）：换手>10% + 量比>5 + 低位 → 吸筹。"""
    result = _analyze(_low_position_df(), turnover=12.0, volume_ratio=6.0)
    t = _turnover(result)
    assert "主力吸筹" in t.scenario
    assert "顺势跟进" in t.action_advice


def test_cross_rule_3_high_position_strong_volume_distribution() -> None:
    """量比×换手铁律三（高位）：换手>10% + 量比>5 + 高位 → 出货风险。"""
    result = _analyze(_high_position_df(), turnover=12.0, volume_ratio=6.0)
    t = _turnover(result)
    assert "出货风险" in t.scenario
    assert "不做接盘侠" in t.action_advice


def test_cross_rule_4_high_turnover_low_volume_ratio_is_retreat() -> None:
    """量比×换手铁律四：换手>5% + 量比<2 → 资金撤退，果断离场。"""
    result = _analyze(_flat_df(), turnover=8.0, volume_ratio=1.1)
    t = _turnover(result)
    assert "资金撤退" in t.scenario
    assert "果断离场" in t.action_advice


def test_cross_rule_1_standard_launch_signal() -> None:
    """量比×换手铁律一：换手>5% + 量比2-3 → 标准启动。"""
    result = _analyze(_flat_df(), turnover=6.0, volume_ratio=2.5)
    t = _turnover(result)
    assert "标准启动" in t.scenario


def test_cross_rule_2_continuous_funding_accumulation() -> None:
    """量比×换手铁律二：换手5-10% + 量比3-5 → 资金持续加码。"""
    result = _analyze(_flat_df(), turnover=7.0, volume_ratio=4.0)
    t = _turnover(result)
    assert "主升浪" in t.scenario


def test_cross_bullish_rules_suppressed_at_high_position() -> None:
    """安全护栏：高位不输出追涨交叉信号，回退到位置场景链。"""
    result = _analyze(_high_position_df(), turnover=6.0, volume_ratio=2.5)
    t = _turnover(result)
    assert "标准启动" not in t.scenario


def test_low_position_dead_turnover_forbids_bottom_fishing() -> None:
    """回归：低位 + <1% 换手 → 死股，禁止抄底。"""
    result = _analyze(_low_position_df(), turnover=0.5)
    t = _turnover(result)
    assert t.status == TurnoverStatus.DEAD
    assert "禁止抄底" in t.action_advice


def test_high_position_heavy_volume_down_no_high_turnover_fallback() -> None:
    """回归：高位 + 放量下跌（非超高风险档）→ 高位无承接。"""
    df = _high_position_df()
    df.iloc[-1, df.columns.get_loc("open")] = 27.5
    df.iloc[-1, df.columns.get_loc("close")] = 27.0
    df.iloc[-1, df.columns.get_loc("high")] = 27.6
    df.iloc[-1, df.columns.get_loc("low")] = 26.8
    df.iloc[-1, df.columns.get_loc("volume")] = 6e6
    result = _analyze(df, turnover=12.0)
    t = _turnover(result)
    assert t.status == TurnoverStatus.HIGH
    assert "高位无承接" in t.scenario
