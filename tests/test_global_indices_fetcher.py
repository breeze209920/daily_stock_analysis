# -*- coding: utf-8 -*-
"""
全球主要指数抓取与昨收涨跌幅计算容灾测试
"""

from unittest.mock import MagicMock, patch
import pandas as pd
import pytest

from data_provider.yfinance_fetcher import YfinanceFetcher
from src.services.pre_market_service import _yf_snapshot


def _make_mock_hist(closes: list[float]) -> pd.DataFrame:
    """构造含 Close 的模拟 DataFrame。"""
    dates = pd.date_range("2026-08-01", periods=len(closes), freq="B")
    return pd.DataFrame({
        "Open": closes,
        "High": [c * 1.01 for c in closes],
        "Low": [c * 0.99 for c in closes],
        "Close": closes,
        "Volume": [1000000.0] * len(closes),
    }, index=dates)


def test_yfinance_fetcher_multi_day_pct():
    """测试多日数据正常计算涨跌幅。"""
    fetcher = YfinanceFetcher()
    mock_yf = MagicMock()
    mock_ticker = MagicMock()
    # 模拟两日数据：昨收 100，今收 105 (+5%)
    mock_ticker.history.return_value = _make_mock_hist([100.0, 105.0])
    mock_yf.Ticker.return_value = mock_ticker

    item = fetcher._fetch_yf_ticker_data(mock_yf, "^KS11", "KOSPI", "KS11")
    assert item is not None
    assert item["current"] == 105.0
    assert item["prev_close"] == 100.0
    assert item["change_pct"] == 5.0
    assert item["change"] == 5.0


def test_yfinance_fetcher_single_day_with_fast_info():
    """测试单日数据时使用 fast_info 中的 previous_close 避免算成 0.00%。"""
    fetcher = YfinanceFetcher()
    mock_yf = MagicMock()
    mock_ticker = MagicMock()
    # history 只返回了 1 行数据
    mock_ticker.history.return_value = _make_mock_hist([102.5])
    mock_ticker.fast_info.previous_close = 100.0
    mock_yf.Ticker.return_value = mock_ticker

    item = fetcher._fetch_yf_ticker_data(mock_yf, "^KS11", "KOSPI", "KS11")
    assert item is not None
    assert item["current"] == 102.5
    assert item["prev_close"] == 100.0
    assert item["change_pct"] == 2.5
    assert item["change"] == 2.5


def test_yfinance_topx_multi_symbol_fallback():
    """测试东证指数 TOPX 多符号容灾。"""
    fetcher = YfinanceFetcher()
    mock_yf = MagicMock()

    # 模拟 ^TOPX 失败但 ^TPX 成功
    def _mock_ticker_init(sym):
        m = MagicMock()
        if sym == "^TOPX":
            m.history.return_value = pd.DataFrame()
        else:
            m.history.return_value = _make_mock_hist([2000.0, 2020.0])
        return m

    mock_yf.Ticker.side_effect = _mock_ticker_init

    item = fetcher._fetch_yf_ticker_data(mock_yf, ["^TOPX", "^TPX", "1306.T"], "东证指数", "TOPX")
    assert item is not None
    assert item["code"] == "TOPX"
    assert item["change_pct"] == 1.0


def test_pre_market_yf_snapshot():
    """测试 pre_market_service._yf_snapshot。"""
    with patch("yfinance.Ticker") as mock_ticker_cls:
        mock_ticker = MagicMock()
        mock_ticker.history.return_value = _make_mock_hist([5000.0, 5050.0])
        mock_ticker_cls.return_value = mock_ticker

        res = _yf_snapshot("^GSPC", "标普500")
        assert res is not None
        assert res["current"] == 5050.0
        assert res["prev_close"] == 5000.0
        assert res["change_pct"] == 1.0
