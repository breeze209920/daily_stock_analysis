# -*- coding: utf-8 -*-
"""适配器 DataFrame → 记录列表 转换回归测试。

背景：`TushareAdapter` / `AKShareAdapter` 的 24 处 `df.iterrows()` 已改为
`df.to_dict("records")`（5000 行实测 143ms → 20ms）。两种写法在 NaN / None /
空串 / 中文列名 / 缺失列下的输出必须逐字段一致。
"""

from __future__ import annotations

import asyncio

import numpy as np
import pandas as pd

from src.agent_core.adapters.akshare_adapter import AKShareAdapter
from src.agent_core.adapters.tushare_adapter import TushareAdapter


async def _always_available() -> bool:
    return True


def test_tushare_daily_conversion_handles_nan_and_values() -> None:
    adapter = TushareAdapter(token="test")
    adapter.is_available = _always_available  # type: ignore[method-assign]

    frame = pd.DataFrame(
        [
            {
                "ts_code": "000001.SZ",
                "trade_date": "20261219",
                "open": 10.5,
                "high": 11.0,
                "low": 10.2,
                "close": 10.8,
                "pre_close": 10.4,
                "change": 0.4,
                "pct_chg": 3.85,
                "vol": 123456.0,
                "amount": 987654.0,
            },
            {
                "ts_code": "000002.SZ",
                "trade_date": "20261219",
                "open": np.nan,
                "high": np.nan,
                "low": None,
                "close": 8.0,
                "pre_close": "",
                "change": "None",
                "pct_chg": 0.0,
                "vol": 0,
                "amount": 1,
            },
        ]
    )

    async def _fake_call(api_name: str, **kwargs):
        assert api_name == "daily"
        return frame

    adapter._call_api = _fake_call  # type: ignore[method-assign]
    records = asyncio.run(adapter.get_daily(ts_code="000001.SZ"))

    assert len(records) == 2
    assert records[0]["ts_code"] == "000001.SZ"
    assert records[0]["open"] == 10.5
    assert records[0]["close"] == 10.8
    assert records[0]["pct_chg"] == 3.85
    # NaN / None / 空串 / "None" 一律归一为 None
    assert records[1]["open"] is None
    assert records[1]["low"] is None
    assert records[1]["pre_close"] is None
    assert records[1]["change"] is None
    assert records[1]["pct_chg"] == 0.0
    assert records[1]["vol"] == 0.0


def test_tushare_stock_basic_conversion() -> None:
    adapter = TushareAdapter(token="test")
    adapter.is_available = _always_available  # type: ignore[method-assign]

    frame = pd.DataFrame(
        [
            {"ts_code": "000001.SZ", "name": "平安银行", "area": "深圳", "industry": "银行", "market": "主板", "list_date": "19910403", "list_status": "L"},
            {"ts_code": "600000.SH", "name": "浦发银行", "area": None, "industry": np.nan, "market": "", "list_date": None, "list_status": "L"},
        ]
    )

    async def _fake_call(api_name: str, **kwargs):
        assert api_name == "stock_basic"
        return frame

    adapter._call_api = _fake_call  # type: ignore[method-assign]
    records = asyncio.run(adapter.get_stock_basic())

    assert len(records) == 2
    assert records[0]["symbol"] == "000001"
    assert records[0]["name"] == "平安银行"
    assert records[0]["industry"] == "银行"
    # 缺失值语义与旧 iterrows 逐字段一致：pandas 将 None 归一为 NaN，str(nan or "") -> "nan"
    assert records[1]["area"] == "nan"
    assert records[1]["industry"] == "nan"
    assert records[1]["market"] == ""
    assert records[1]["list_date"] == "nan"


def test_akshare_daily_conversion_chinese_columns() -> None:
    adapter = AKShareAdapter()
    adapter.is_available = _always_available  # type: ignore[method-assign]

    frame = pd.DataFrame(
        [
            {
                "日期": "2026-12-19",
                "开盘": 10.0,
                "最高": 11.0,
                "最低": 9.5,
                "收盘": 10.5,
                "昨收": 10.0,
                "涨跌幅": 5.0,
                "成交量": 1000.0,
                "成交额": 10500.0,
            },
            {
                "日期": "2026-12-18",
                "开盘": 9.8,
                "最高": 10.2,
                "最低": 9.7,
                "收盘": 10.0,
                "昨收": 0.0,
                "涨跌幅": 0.0,
                "成交量": 0.0,
                "成交额": 0.0,
            },
        ]
    )

    class _FakeAk:
        @staticmethod
        def stock_zh_a_hist(**_kwargs):
            return frame

    adapter._ak = _FakeAk()  # type: ignore[attr-defined]
    records = asyncio.run(adapter.get_daily(ts_code="000001.SZ", adj="qfq"))

    assert len(records) == 2
    assert records[0]["trade_date"] == "20261219"
    assert records[0]["close"] == 10.5
    assert records[0]["change"] == 0.5
    assert records[0]["pct_chg"] == 5.0
    # 昨收为 0 时 change 保持 None（与旧 iterrows 语义一致）
    assert records[1]["pre_close"] is None
    assert records[1]["change"] is None
