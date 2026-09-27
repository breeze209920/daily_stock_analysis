"""Deterministic paper broker used for lifecycle and concurrency verification.

涨跌停与停牌：按板块拦截（口径见 ``trading_rules``），前收、当日高低与成交量由下单
链路随 ``metadata`` 传入，取不到时对应规则不拦。T+1 在 ``OrderService`` 下单时强制。
本适配器用于验证订单生命周期与并发，不作为撮合真实性保证；口径取舍见 ``runtime.py``。
"""

from __future__ import annotations

from typing import Any

from src.stock_platform.brokers.base import (
    BrokerAccount,
    BrokerAdapterError,
    BrokerOrderRequest,
    BrokerOrderResult,
    BrokerPosition,
)
from src.stock_platform.trading_rules import block_reason, resolve_limits


class PaperBrokerAdapter:
    broker_id = "paper"

    def connect(self, config: dict[str, Any]) -> None:
        del config

    def submit_order(self, request: BrokerOrderRequest) -> BrokerOrderResult:
        if request.quantity <= 0:
            raise BrokerAdapterError("invalid_quantity", "Order quantity must be positive")
        fill_price = float(request.limit_price or request.reference_price or 0.0)
        if fill_price <= 0:
            raise BrokerAdapterError(
                "missing_reference_price",
                "Paper orders require a limit or reference price",
            )
        self._assert_tradable(request=request, fill_price=fill_price)
        fee_bps = float(request.metadata.get("fee_bps") or 1.0)
        fee = round(fill_price * request.quantity * fee_bps / 10000.0, 8)
        return BrokerOrderResult(
            status="filled",
            broker_order_id=f"paper-order-{request.order_intent_id}",
            filled_quantity=float(request.quantity),
            average_fill_price=fill_price,
            fee=fee,
            fill_id=f"paper-fill-{request.order_intent_id}",
            raw={"simulated": True, "fee_bps": fee_bps},
        )

    def _assert_tradable(
        self, *, request: BrokerOrderRequest, fill_price: float
    ) -> None:
        """按板块拦截涨跌停与停牌：一字板买不进/卖不出、成交价越界、停牌当日不成交。

        ``prev_close`` / ``bar_high`` / ``bar_low`` / ``bar_volume`` 由下单链路随
        ``metadata`` 传入（策略运行循环取最新两根日线即可）；取不到时不拦截，
        与既往行为一致，避免误伤。
        """
        up_limit, down_limit = resolve_limits(
            market=request.market,
            symbol=request.symbol,
            prev_close=request.metadata.get("prev_close"),
            name=request.metadata.get("stock_name"),
        )
        reason = block_reason(
            side=request.side,
            reference_price=fill_price,
            up_limit=up_limit,
            down_limit=down_limit,
            high=request.metadata.get("bar_high"),
            low=request.metadata.get("bar_low"),
            volume=request.metadata.get("bar_volume"),
        )
        if reason is None:
            return
        raise BrokerAdapterError(
            reason,
            f"Paper order blocked by {reason}: {request.side} {request.symbol} "
            f"@ {fill_price}（当日涨跌停 {down_limit} ~ {up_limit}）",
            retryable=False,
            raw={"up_limit": up_limit, "down_limit": down_limit},
        )

    def get_order(self, broker_order_id: str) -> BrokerOrderResult:
        raise BrokerAdapterError(
            "paper_order_lookup_unsupported",
            f"Paper order lookup is not persistent: {broker_order_id}",
            retryable=False,
        )

    def cancel_order(self, broker_order_id: str) -> bool:
        return bool(broker_order_id)

    def get_account(self) -> BrokerAccount:
        return BrokerAccount(
            account_id="paper",
            currency="USD",
            cash=0.0,
            equity=0.0,
            raw={"simulated": True},
        )

    def get_positions(self) -> list[BrokerPosition]:
        return []
