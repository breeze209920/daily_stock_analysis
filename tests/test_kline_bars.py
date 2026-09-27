# -*- coding: utf-8 -*-
"""K 线 DataFrame → KLineBar 序列化单测（离线，验证列向量化改造后行为一致）。"""


import pandas as pd

from api.v1.endpoints.kline import _df_to_bars


def test_daily_bars_convert_ohlcv_and_indicators():
    df = pd.DataFrame({
        "date": [pd.Timestamp("2026-08-03"), pd.Timestamp("2026-08-04")],
        "open": [10.0, 10.2],
        "high": [10.5, 10.8],
        "low": [9.8, 10.0],
        "close": [10.2, 10.6],
        "volume": [10000.0, 12000.0],
        "ma5": [10.05, 10.15],
        "ma20": [9.95, 10.05],
    })
    bars = _df_to_bars(df, is_minute=False)

    assert len(bars) == 2
    assert bars[0].date == "2026-08-03"
    assert bars[0].close == 10.2
    assert bars[0].volume == 10000.0
    assert bars[1].ma5 == 10.15
    # 缺失列输出 None，不抛异常
    assert bars[0].macd is None
    assert bars[0].sentiment_score is None


def test_minute_bars_keep_time_and_truncate_to_minute():
    df = pd.DataFrame({
        "date": [pd.Timestamp("2026-08-04 09:30:12"), pd.Timestamp("2026-08-04 09:31:00")],
        "open": [10.0, 10.05],
        "high": [10.2, 10.1],
        "low": [9.9, 10.0],
        "close": [10.1, 10.05],
        "volume": [1000.0, 1500.0],
    })
    bars = _df_to_bars(df, is_minute=True)

    assert len(bars) == 2
    # 分钟线保留 'YYYY-MM-DD HH:MM'，同一天多根拥有不同时间戳
    assert bars[0].date == "2026-08-04 09:30"
    assert bars[1].date == "2026-08-04 09:31"
    assert bars[0].close == 10.1


def test_cold_cache_minute_period_uses_fetcher(monkeypatch):
    """分钟周期冷缓存时也必须初始化 df，不能因 UnboundLocalError 返回 500。"""
    from api.v1.endpoints import kline as kline_module

    frame = pd.DataFrame({
        "date": pd.date_range("2026-08-04 09:30", periods=30, freq="min"),
        "open": [10.0] * 30,
        "high": [10.2] * 30,
        "low": [9.9] * 30,
        "close": [10.1] * 30,
        "volume": [1000.0] * 30,
    })
    monkeypatch.setattr(
        kline_module,
        "_fetch_minute_bars",
        lambda stock_code, period, days: (frame.copy(), "unit-test"),
    )
    with kline_module._kline_cache_lock:
        kline_module._kline_cache.clear()

    response = kline_module.get_multi_period_kline(
        "UNIT600519",
        "1min",
        False,
        True,
    )

    assert len(response.periods) == 1
    assert response.periods[0].period == "1min"
    assert len(response.periods[0].bars) == 30
    assert response.periods[0].error is None


def test_string_dates_and_report_annotation_injection():
    df = pd.DataFrame({
        "date": ["2026-08-04 09:30", "2026-08-05"],
        "close": [10.0, 10.5],
    })
    report_map = {
        "2026-08-04 09:30": {"sentiment_score": 72, "action": "buy", "id": 101},
        "2026-08-05": {"sentiment_score": 60, "action": "hold", "id": 102},
    }
    bars = _df_to_bars(df, report_map=report_map, is_minute=True)

    assert bars[0].date == "2026-08-04 09:30"
    assert bars[0].sentiment_score == 72
    assert bars[0].action == "buy"
    assert bars[0].report_id == 101
    assert bars[1].report_id == 102


def test_empty_or_missing_date_column_returns_empty():
    assert _df_to_bars(pd.DataFrame(), is_minute=True) == []
    assert _df_to_bars(pd.DataFrame({"open": [1.0, 2.0]}), is_minute=False) == []
    # 部分行日期为空时跳过该行
    df = pd.DataFrame({"date": [None, "2026-08-04"], "close": [1.0, 2.0]})
    bars = _df_to_bars(df, is_minute=False)
    assert len(bars) == 1
    assert bars[0].date == "2026-08-04"


def test_compute_technical_score_macd_status_semantics():
    """MACD 状态按 DIF/DEA 相对位置输出 golden_cross/death_cross/neutral。"""
    from api.v1.endpoints.kline import _compute_technical_score

    # 金叉：DIF > DEA（无论零轴上下）
    golden = pd.DataFrame({
        "date": pd.date_range("2026-08-01", periods=5),
        "close": [10, 10.2, 10.4, 10.6, 10.8],
        "ma5": [10.1, 10.2, 10.3, 10.4, 10.5],
        "ma10": [10.0, 10.1, 10.2, 10.3, 10.4],
        "ma20": [10.0, 10.0, 10.1, 10.1, 10.2],
        "macd": [0.3, 0.4, 0.5, 0.6, 0.7],
        "macd_signal": [0.2, 0.3, 0.4, 0.5, 0.6],
        "rsi": [55, 56, 57, 58, 59],
    })
    assert _compute_technical_score(golden).macd_status == "golden_cross"

    # 死叉：DIF < DEA
    death = golden.copy()
    death["macd"] = [0.6, 0.5, 0.4, 0.3, 0.2]
    death["macd_signal"] = [0.7, 0.6, 0.5, 0.4, 0.3]
    assert _compute_technical_score(death).macd_status == "death_cross"

    # 无 MACD 列：neutral
    no_macd = golden.drop(columns=["macd", "macd_signal"])
    assert _compute_technical_score(no_macd).macd_status == "neutral"


def test_enrich_df_adds_kdj_indicator():
    """_enrich_df_with_indicators 为标准 K 线补齐 KDJ(9,3,3) 三值。"""
    # 30 根上升趋势 K 线（high/low 围绕 close 波动）
    import numpy as np

    from api.v1.endpoints.kline import _enrich_df_with_indicators

    n = 30
    rng = np.random.default_rng(42)
    closes = np.linspace(10, 12, n) + rng.normal(0, 0.05, n)
    df = pd.DataFrame({
        "date": pd.date_range("2026-07-01", periods=n),
        "open": closes - 0.05,
        "high": closes + 0.15,
        "low": closes - 0.15,
        "close": closes,
        "volume": 10000.0,
    })
    enriched = _enrich_df_with_indicators(df)
    last = enriched.iloc[-1]
    assert "kdj_k" in enriched.columns and "kdj_d" in enriched.columns and "kdj_j" in enriched.columns
    assert 0 <= last["kdj_k"] <= 100 and 0 <= last["kdj_d"] <= 100
    # 上升趋势下 K > D（多头排列），J 高于 K
    assert last["kdj_k"] > last["kdj_d"]
    assert last["kdj_j"] > last["kdj_k"]

    # 序列化到 KLineBar 字段
    bars = _df_to_bars(enriched, is_minute=False)
    assert bars[-1].kdj_k is not None
    assert bars[-1].kdj_d is not None
    assert bars[-1].kdj_j is not None


def test_compute_technical_score_kdj_status():
    """KDJ K/D 相对位置输出 golden_cross/death_cross/oversold。"""
    from api.v1.endpoints.kline import _compute_technical_score

    golden = pd.DataFrame({
        "date": pd.date_range("2026-08-01", periods=5),
        "close": [10, 10.2, 10.4, 10.6, 10.8],
        "ma5": [10.1, 10.2, 10.3, 10.4, 10.5],
        "ma10": [10.0, 10.1, 10.2, 10.3, 10.4],
        "ma20": [10.0, 10.0, 10.1, 10.1, 10.2],
        "macd": [0.3, 0.4, 0.5, 0.6, 0.7],
        "macd_signal": [0.2, 0.3, 0.4, 0.5, 0.6],
        "rsi": [55, 56, 57, 58, 59],
        "kdj_k": [50, 55, 60, 65, 70],
        "kdj_d": [45, 48, 52, 56, 60],
        "kdj_j": [60, 69, 76, 83, 90],
    })
    assert _compute_technical_score(golden).kdj_status == "golden_cross"

    oversold = golden.copy()
    oversold["kdj_k"] = [15, 14, 13, 12, 11]
    oversold["kdj_d"] = [20, 19, 18, 17, 16]
    oversold["kdj_j"] = [5, 4, 3, 2, 1]
    assert _compute_technical_score(oversold).kdj_status == "oversold"


def test_compute_technical_score_nan_indicators_no_crash():
    """指标为 NaN/缺失（如分钟线首段数据不足）时评分不崩溃且状态降级 neutral。

    回归：rsi_v=None 时旧代码 `elif rsi_v <= 45` 抛 TypeError 导致
    GET /api/v1/kline/{code}?periods=1min 返回 500。
    """
    from api.v1.endpoints.kline import _compute_technical_score

    nan_df = pd.DataFrame({
        "date": pd.date_range("2026-08-16 09:30", periods=5, freq="min"),
        "close": [10.0, 10.1, 10.2, 10.3, 10.4],
        "ma5": [float("nan")] * 5,
        "ma10": [float("nan")] * 5,
        "ma20": [float("nan")] * 5,
        "macd": [float("nan")] * 5,
        "macd_signal": [float("nan")] * 5,
        "rsi": [float("nan")] * 5,
        "kdj_k": [float("nan")] * 5,
        "kdj_d": [float("nan")] * 5,
        "kdj_j": [float("nan")] * 5,
    })
    score = _compute_technical_score(nan_df)
    assert score.rsi_status == "neutral"
    assert score.macd_status == "neutral"
    assert score.kdj_status == "neutral"
    assert score.momentum_score == 50.0
