"""Equity market data providers migrated from QuantDinger."""

from data_provider.equity.base import (
    EquityBar,
    EquityDataError,
    EquityProvider,
    EquityQuote,
    normalize_bars,
)
from data_provider.equity.service import EquityMarketDataService, get_equity_market_data_service

__all__ = [
    "EquityBar",
    "EquityDataError",
    "EquityProvider",
    "EquityQuote",
    "EquityMarketDataService",
    "get_equity_market_data_service",
    "normalize_bars",
]

