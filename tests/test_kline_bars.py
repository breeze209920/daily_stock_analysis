# -*- coding: utf-8 -*-
"""K 线 DataFrame → KLineBar 序列化单测（离线，验证列向量化改造后行为一致）。"""

from datetime import datetime

import pandas as pd
import pytest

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
