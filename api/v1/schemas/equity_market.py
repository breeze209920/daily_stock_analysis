"""Schemas for normalized equity market data."""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class EquityQuoteResponse(BaseModel):
    market: str
    symbol: str
    source: str
    price: Optional[float] = None
    open: Optional[float] = None
    high: Optional[float] = None
    low: Optional[float] = None
    previous_close: Optional[float] = None
    change: Optional[float] = None
    change_percent: Optional[float] = None
    volume: Optional[float] = None
    amount: Optional[float] = None
    currency: str = ""
    provider_timestamp: Optional[str] = None


class EquityBarItem(BaseModel):
    timestamp_utc: int
    trade_date: str
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    amount: Optional[float] = None
    source: str = ""


class EquityKLineResponse(BaseModel):
    market: str
    symbol: str
    timeframe: str
    bars: list[EquityBarItem] = Field(default_factory=list)
    total: int = 0


class EquityStoredKLineResponse(BaseModel):
    market: str
    symbol: str
    timeframe: str
    bars: list[EquityBarItem] = Field(default_factory=list)
    total: int = 0

