"""Broker adapter registry."""

from __future__ import annotations

from src.stock_platform.brokers.alpaca import AlpacaEquityBrokerAdapter
from src.stock_platform.brokers.base import BrokerAdapter, BrokerAdapterError
from src.stock_platform.brokers.ibkr import IBKRStockBrokerAdapter
from src.stock_platform.brokers.paper import PaperBrokerAdapter


def get_broker_adapter(broker_id: str) -> BrokerAdapter:
    clean = (broker_id or "").strip().lower()
    if clean == "paper":
        return PaperBrokerAdapter()
    if clean == "alpaca":
        return AlpacaEquityBrokerAdapter()
    if clean == "ibkr":
        return IBKRStockBrokerAdapter()
    raise BrokerAdapterError("unsupported_broker", f"Unsupported broker: {broker_id}")
