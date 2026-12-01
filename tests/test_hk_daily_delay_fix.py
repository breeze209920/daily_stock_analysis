# -*- coding: utf-8 -*-
"""上游移植（2026-12-01 D4b，#2627）：yfinance 日线边界与盘中 bar 防护回归。

- yf.download 的 ``end`` 是左闭右开：取到 end_date 当日必须 end+1，且取回后
  裁掉越界行；
- pipeline 主取数点显式限定 end_date=target_date 并过滤未收盘 bar；
- alert 指标评估按市场时区/收盘时刻裁剪当日未收盘 bar。
"""
from datetime import date, datetime, timezone
from unittest.mock import MagicMock, patch

import pandas as pd

from data_provider.yfinance_fetcher import YfinanceFetcher
from src.core.pipeline import StockAnalysisPipeline
from src.services.alert_indicators import evaluate_indicator_alert


def _make_yf_frame(dates, closes, tz=None) -> pd.DataFrame:
    index = pd.DatetimeIndex(dates, name="Date")
    if tz is not None:
        index = index.tz_localize(tz)
    df = pd.DataFrame(
        {
            "Open": [c - 0.1 for c in closes],
            "High": [c + 0.1 for c in closes],
            "Low": [c - 0.2 for c in closes],
            "Close": closes,
            "Volume": [1_000_000 for _ in closes],
        },
        index=index,
    )
    df.columns = pd.MultiIndex.from_product([df.columns, ["2142.HK"]])
    return df


def test_yfinance_passes_exclusive_end_plus_one_and_clamps_bars() -> None:
    """yf.download 排除 end：取到 end_date 需要 end+1；越界行必须裁掉。"""
    captured = {}

    def fake_download(*, tickers, start, end, progress, auto_adjust, multi_level_index):
        captured["tickers"] = tickers
        captured["start"] = start
        captured["end"] = end
        assert end == "2026-11-24"  # end_date 2026-11-23 + 1 天
        return _make_yf_frame(
            ["2026-11-20", "2026-11-23", "2026-11-24"],
            [8.40, 8.85, 8.99],
            tz="Asia/Hong_Kong",
        )

    fetcher = YfinanceFetcher()
    with patch("yfinance.download", side_effect=fake_download):
        df = fetcher.get_daily_data("HK02142", start_date="2026-11-01", end_date="2026-11-23")

    assert captured == {"tickers": "2142.HK", "start": "2026-11-01", "end": "2026-11-24"}
    assert df["date"].dt.strftime("%Y-%m-%d").tolist() == ["2026-11-20", "2026-11-23"]
    assert df["close"].tolist() == [8.40, 8.85]


def test_pipeline_limits_end_date_and_drops_future_bars() -> None:
    """盘中预发/未来 bar 不得进入保存链路。"""
    pipeline = StockAnalysisPipeline.__new__(StockAnalysisPipeline)
    pipeline.db = MagicMock()
    pipeline.db.has_today_data.return_value = False
    pipeline.fetcher_manager = MagicMock()
    pipeline.fetcher_manager.get_stock_name.return_value = "Toyota"

    def _daily_row(day: str, close: float) -> dict:
        return {
            "date": day, "open": close - 5.0, "high": close + 5.0, "low": close - 10.0,
            "close": close, "volume": 1000, "amount": close * 1000.0, "pct_chg": 1.0,
            "ma5": close, "ma10": close, "ma20": close, "volume_ratio": 1.0,
        }

    frame = pd.DataFrame([
        _daily_row("2026-11-24", 2800.0),
        _daily_row("2026-11-25", 2950.0),  # 未收盘/预发行
    ])
    pipeline.fetcher_manager.get_daily_data.return_value = (frame, "FakeFetcher")
    pipeline.db.save_daily_data.return_value = 1

    with patch(
        "src.core.pipeline.get_effective_trading_date",
        return_value=date(2026, 11, 24),
    ):
        ok, err = pipeline.fetch_and_save_stock_data(
            "7203.T", current_time=datetime(2026, 11, 25, 10, 0)
        )

    assert (ok, err) == (True, None)
    _, kwargs = pipeline.fetcher_manager.get_daily_data.call_args
    assert kwargs.get("end_date") == "2026-11-24"
    saved_df = pipeline.db.save_daily_data.call_args[0][0]
    assert saved_df["date"].astype(str).tolist() == ["2026-11-24"]


def test_alert_indicators_drops_us_intraday_bar_on_utc_server() -> None:
    """17:00 UTC（12:00 NY）的美股盘中 bar 必须被裁掉。"""
    dates = [date(2026, 11, 20), date(2026, 11, 23), date(2026, 11, 24), date(2026, 11, 25)]
    df_intraday = pd.DataFrame({"date": dates, "close": [100.0, 100.0, 90.0, 110.0]})
    utc_intraday = datetime(2026, 11, 25, 17, 0, tzinfo=timezone.utc)

    res = evaluate_indicator_alert(
        "ma_price_cross",
        "AAPL",
        {"window": 2, "direction": "above"},
        df_intraday,
        now=utc_intraday,
    )
    # 盘中 bar 被裁掉后最新 bar 是 11-24（收盘数据）
    assert res.data_timestamp == datetime(2026, 11, 24, 0, 0)

    utc_post_close = datetime(2026, 11, 25, 21, 30, tzinfo=timezone.utc)
    df_closed = pd.DataFrame({"date": dates, "close": [100.0, 100.0, 90.0, 85.0]})
    res_closed = evaluate_indicator_alert(
        "ma_price_cross",
        "AAPL",
        {"window": 2, "direction": "above"},
        df_closed,
        now=utc_post_close,
    )
    assert res_closed.data_timestamp == datetime(2026, 11, 25, 0, 0)
