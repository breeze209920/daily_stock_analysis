"""Normalized equity provider contracts."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

# 审计 M18：EquityDataError 桥接进 data_provider 主异常体系——原独立继承
# RuntimeError，manager/服务层的 ``except DataFetchError`` 降级链与
# note_daily_source_failure 健康度判定均无法识别 equity 源故障。多继承后
# 两个体系的 catch 语义均命中（equity 内部捕获不变，retryable/code 结构
# 字段保留）。data_provider.base 不反向依赖 equity，无循环 import。
from ..base import DataFetchError


@dataclass(frozen=True)
class EquityBar:
    timestamp_utc: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    amount: Optional[float] = None
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "time": int(self.timestamp_utc),
            "open": float(self.open),
            "high": float(self.high),
            "low": float(self.low),
            "close": float(self.close),
            "volume": float(self.volume),
            "amount": float(self.amount) if self.amount is not None else None,
            "source": self.source,
        }


@dataclass(frozen=True)
class EquityQuote:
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
    provider_timestamp: Optional[datetime] = None
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "market": self.market,
            "symbol": self.symbol,
            "source": self.source,
            "price": self.price,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "previous_close": self.previous_close,
            "change": self.change,
            "change_percent": self.change_percent,
            "volume": self.volume,
            "amount": self.amount,
            "currency": self.currency,
            "provider_timestamp": (
                self.provider_timestamp.astimezone(timezone.utc).isoformat()
                if self.provider_timestamp
                else None
            ),
        }


class EquityDataError(DataFetchError, RuntimeError):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        provider: str = "",
        retryable: bool = True,
    ):
        super().__init__(message)
        self.code = code
        self.provider = provider
        self.retryable = retryable


class EquityProvider(ABC):
    name: str
    markets: frozenset[str]

    @abstractmethod
    def get_quote(self, *, market: str, symbol: str) -> EquityQuote:
        raise NotImplementedError

    @abstractmethod
    def get_klines(
        self,
        *,
        market: str,
        symbol: str,
        timeframe: str,
        limit: int,
        before_time: Optional[int] = None,
        after_time: Optional[int] = None,
    ) -> list[EquityBar]:
        raise NotImplementedError


def normalize_bars(
    bars: Iterable[EquityBar],
    *,
    limit: int,
    before_time: Optional[int] = None,
    after_time: Optional[int] = None,
    source: str = "",
) -> list[EquityBar]:
    normalized: list[EquityBar] = []
    for bar in bars:
        try:
            timestamp = int(bar.timestamp_utc)
            open_price = float(bar.open)
            high = float(bar.high)
            low = float(bar.low)
            close = float(bar.close)
            volume = float(bar.volume or 0.0)
        except (TypeError, ValueError):
            continue
        if not all(
            math.isfinite(value)
            for value in (open_price, high, low, close, volume)
        ):
            continue
        if min(open_price, high, low, close) <= 0:
            continue
        if high < max(open_price, close, low) or low > min(open_price, close, high):
            continue
        if before_time is not None and timestamp >= int(before_time):
            continue
        if after_time is not None and timestamp < int(after_time):
            continue
        normalized.append(
            EquityBar(
                timestamp_utc=timestamp,
                open=open_price,
                high=high,
                low=low,
                close=close,
                volume=volume,
                amount=bar.amount,
                source=source or bar.source,
            )
        )
    normalized.sort(key=lambda item: item.timestamp_utc)
    if before_time is None and len(normalized) > max(1, int(limit)):
        normalized = normalized[-max(1, int(limit)):]
    return normalized
