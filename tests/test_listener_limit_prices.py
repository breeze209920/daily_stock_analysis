# -*- coding: utf-8 -*-
"""ListenerNode 涨跌停价加载的回归测试。

背景（2026-10-26）：线上日志出现 10 次
``Failed to fetch limit prices: 'NoneType' object has no attribute 'get'``。
根因是外部数据源返回的列表里混进了 ``None``（或库内股票记录为 ``None``），
整批涨跌停价因此被丢弃，策略判断直接失效。
"""

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src.nodes.listener.node import ListenerNode

_PATCH_TARGET = "src.nodes.listener.node.data_source_manager.get_stk_limit"


def _make_node(valid_stocks):
    """绕过 __init__（它会拉起 redis/mongo 等 manager），只装本用例需要的状态。"""
    node = object.__new__(ListenerNode)
    node.node_id = "test"
    node.logger = logging.getLogger("test.listener")
    node._config = SimpleNamespace(limit_fetch_time="00:00")
    node._last_limit_fetch_date = None
    node._limit_stocks = {}
    node._get_valid_stocks_from_db = AsyncMock(return_value=valid_stocks)
    return node


def _run(node):
    asyncio.run(node._fetch_limit_prices_if_needed())


def test_dirty_payload_keeps_valid_rows_and_does_not_raise():
    node = _make_node(
        {
            "000001.SZ": {"name": "平安银行"},
            # 库内记录可能是 None，取 name 不能直接 .get
            "600519.SH": None,
        }
    )
    payload = [
        {"ts_code": "000001.SZ", "up_limit": 11.0},
        None,
        "not-a-dict",
        {"ts_code": ""},
        {"ts_code": "600519.SH", "up_limit": 1800.0},
    ]

    with patch(_PATCH_TARGET, new=AsyncMock(return_value=(payload, "sina"))):
        _run(node)

    assert set(node._limit_stocks) == {"000001.SZ", "600519.SH"}
    assert node._last_limit_fetch_date is not None


def test_all_none_payload_is_treated_as_empty():
    node = _make_node({"000001.SZ": {"name": "平安银行"}})

    with patch(_PATCH_TARGET, new=AsyncMock(return_value=([None, None], "sina"))):
        _run(node)

    assert node._limit_stocks == {}


def test_st_stock_is_still_filtered():
    node = _make_node({"000001.SZ": {"name": "ST平安"}})

    with patch(
        _PATCH_TARGET,
        new=AsyncMock(return_value=([{"ts_code": "000001.SZ"}], "sina")),
    ):
        _run(node)

    assert node._limit_stocks == {}


def test_source_is_unpacked_from_tuple_contract():
    """get_stk_limit 返回 (data, source)，回归：裸 list mock 会掩盖契约错误。"""
    node = _make_node({"000001.SZ": {"name": "平安银行"}})

    with patch(
        _PATCH_TARGET,
        new=AsyncMock(return_value=([{"ts_code": "000001.SZ", "up_limit": 11.0}], "tushare")),
    ):
        _run(node)

    assert set(node._limit_stocks) == {"000001.SZ"}
    assert node._last_limit_fetch_date is not None
