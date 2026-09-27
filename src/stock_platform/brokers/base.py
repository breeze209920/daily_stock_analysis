"""Normalized broker adapter contracts."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Protocol


@dataclass(frozen=True)
class BrokerOrderRequest:
    order_intent_id: int
    client_order_id: str
    market: str
    symbol: str
    side: str
    order_type: str
    quantity: float
    limit_price: float = 0.0
    reference_price: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class BrokerOrderResult:
    status: str
    broker_order_id: str
    filled_quantity: float = 0.0
    average_fill_price: float = 0.0
    fee: float = 0.0
    fill_id: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class BrokerPosition:
    symbol: str
    side: str
    quantity: float
    average_entry_price: float
    market_price: float = 0.0
    unrealized_pnl: float = 0.0
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class BrokerAccount:
    account_id: str
    currency: str
    cash: float
    equity: float
    buying_power: float = 0.0
    raw: dict[str, Any] = field(default_factory=dict)


class BrokerAdapter(Protocol):
    broker_id: str

    def connect(self, config: dict[str, Any]) -> None:
        ...

    def submit_order(self, request: BrokerOrderRequest) -> BrokerOrderResult:
        ...

    def get_order(self, broker_order_id: str) -> BrokerOrderResult:
        ...

    def cancel_order(self, broker_order_id: str) -> bool:
        ...

    def get_account(self) -> BrokerAccount:
        ...

    def get_positions(self) -> list[BrokerPosition]:
        ...


class BrokerAdapterError(RuntimeError):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        raw: Optional[dict[str, Any]] = None,
    ):
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.raw = raw or {}
