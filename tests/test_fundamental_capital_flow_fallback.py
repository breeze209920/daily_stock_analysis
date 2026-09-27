# -*- coding: utf-8 -*-
"""Regression test for normalized A-share capital-flow fallback."""

from unittest.mock import patch

from data_provider.fundamental_adapter import AkshareFundamentalAdapter


def test_capital_flow_uses_normalized_stock_flow_fetcher_first() -> None:
    flow = {
        "date": "2026-09-21",
        "main_net_inflow": 123_000_000,
        "main_net_inflow_ratio": 6.5,
    }
    adapter = AkshareFundamentalAdapter()

    with patch(
        "data_provider.fundamental_adapter.AkshareFundamentalAdapter._get_sina_capital_flow",
        return_value={},
    ), patch(
        "data_provider.akshare_fetcher.AkshareFetcher.get_stock_fund_flow",
        return_value=flow,
    ):
        result = adapter.get_capital_flow("603663")

    assert result["status"] == "partial"
    assert result["stock_flow"] == flow
    assert "capital_stock:AkshareFetcher.stock_individual_fund_flow" in result["source_chain"]


def test_capital_flow_prefers_sina_independent_source() -> None:
    adapter = AkshareFundamentalAdapter()
    sina_flow = {
        "date": "2026-09-18",
        "main_net_inflow": 91_217_859.13,
        "inflow_5d": 128_000_000.0,
        "inflow_10d": 128_000_000.0,
    }

    with patch(
        "data_provider.fundamental_adapter.AkshareFundamentalAdapter._get_sina_capital_flow",
        return_value=sina_flow,
    ):
        result = adapter.get_capital_flow("603663")

    assert result["status"] == "partial"
    assert result["stock_flow"] == sina_flow
    assert result["source_chain"] == ["capital_stock:sina_moneyflow"]
