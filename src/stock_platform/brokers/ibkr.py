"""Interactive Brokers adapter using the optional ib_insync runtime."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

from src.stock_platform.brokers.base import (
    BrokerAccount,
    BrokerAdapterError,
    BrokerOrderRequest,
    BrokerOrderResult,
    BrokerPosition,
)


class IBKRStockBrokerAdapter:
    broker_id = "ibkr"

    def __init__(self):
        self._ib = None
        self._account = ""
        self._lock = threading.RLock()

    def connect(self, config: dict[str, Any]) -> None:
        host = str(config.get("ibkr_host") or config.get("host") or "127.0.0.1")
        port = int(config.get("ibkr_port") or config.get("port") or 7497)
        client_id = int(config.get("ibkr_client_id") or config.get("client_id") or 7)
        account = str(config.get("ibkr_account") or config.get("account") or "").strip()
        readonly = bool(config.get("readonly", False))
        timeout = float(config.get("timeout") or 20.0)
        with self._lock:
            if self._ib is not None and self._ib.isConnected():
                return
            try:
                ib_insync = _ib_insync()
                _ensure_event_loop()
                self._ib = ib_insync.IB()
                self._ib.connect(
                    host=host,
                    port=port,
                    clientId=client_id,
                    readonly=readonly,
                    timeout=timeout,
                )
                accounts = list(self._ib.managedAccounts() or [])
                self._account = account or (accounts[0] if accounts else "")
            except Exception as exc:
                self._ib = None
                raise BrokerAdapterError(
                    "ibkr_connect_failed",
                    f"IBKR connection failed: {exc}",
                ) from exc

    def submit_order(self, request: BrokerOrderRequest) -> BrokerOrderResult:
        ib_insync = _ib_insync()
        self._ensure_connected()
        try:
            contract = ib_insync.Stock(
                symbol=_ibkr_symbol(request.symbol),
                exchange="SMART",
                currency=_currency_for_market(request.market),
            )
            qualified = self._ib.qualifyContracts(contract)
            if not qualified:
                raise BrokerAdapterError(
                    "ibkr_contract_invalid",
                    f"Unable to qualify contract: {request.symbol}",
                    retryable=False,
                )
            action = "BUY" if request.side.lower() == "buy" else "SELL"
            if request.order_type == "limit":
                order = ib_insync.LimitOrder(
                    action=action,
                    totalQuantity=request.quantity,
                    lmtPrice=request.limit_price,
                    account=self._account,
                )
            else:
                order = ib_insync.MarketOrder(
                    action=action,
                    totalQuantity=request.quantity,
                    account=self._account,
                )
            trade = self._ib.placeOrder(contract, order)
            self._ib.sleep(1.0)
            status = str(getattr(trade.orderStatus, "status", "") or "")
            filled = float(getattr(trade.orderStatus, "filled", 0) or 0)
            average_price = float(getattr(trade.orderStatus, "avgFillPrice", 0) or 0)
            broker_order_id = str(
                getattr(trade.order, "permId", 0)
                or getattr(trade.order, "orderId", 0)
                or ""
            )
            return BrokerOrderResult(
                status=_normalize_status(status),
                broker_order_id=broker_order_id,
                filled_quantity=filled,
                average_fill_price=average_price,
                fill_id=f"ibkr:{broker_order_id}:{filled}" if broker_order_id and filled else "",
                raw={
                    "status": status,
                    "filled": filled,
                    "remaining": float(getattr(trade.orderStatus, "remaining", 0) or 0),
                },
            )
        except BrokerAdapterError:
            raise
        except Exception as exc:
            raise BrokerAdapterError(
                "ibkr_order_failed",
                f"IBKR order failed: {exc}",
                retryable=True,
            ) from exc

    def get_order(self, broker_order_id: str) -> BrokerOrderResult:
        self._ensure_connected()
        for trade in list(self._ib.trades()) + list(self._ib.openTrades()):
            order = getattr(trade, "order", None)
            candidate = str(
                getattr(order, "permId", 0)
                or getattr(order, "orderId", 0)
                or ""
            )
            if candidate != str(broker_order_id):
                continue
            status = str(getattr(trade.orderStatus, "status", "") or "")
            filled = float(getattr(trade.orderStatus, "filled", 0) or 0)
            average_price = float(
                getattr(trade.orderStatus, "avgFillPrice", 0) or 0
            )
            return BrokerOrderResult(
                status=_normalize_status(status),
                broker_order_id=candidate,
                filled_quantity=filled,
                average_fill_price=average_price,
                fill_id=f"ibkr:{candidate}:{filled}" if filled else "",
                raw={
                    "status": status,
                    "filled": filled,
                    "remaining": float(
                        getattr(trade.orderStatus, "remaining", 0) or 0
                    ),
                },
            )
        raise BrokerAdapterError(
            "ibkr_order_not_found",
            f"IBKR order not found: {broker_order_id}",
        )

    def cancel_order(self, broker_order_id: str) -> bool:
        self._ensure_connected()
        for trade in self._ib.openTrades():
            order = getattr(trade, "order", None)
            candidate = str(getattr(order, "permId", 0) or getattr(order, "orderId", 0) or "")
            if candidate == str(broker_order_id):
                self._ib.cancelOrder(order)
                return True
        return False

    def get_account(self) -> BrokerAccount:
        self._ensure_connected()
        try:
            summary = self._ib.accountSummary(self._account) if self._account else self._ib.accountSummary()
            values = {item.tag: item.value for item in summary}
            return BrokerAccount(
                account_id=self._account,
                currency=str(values.get("Currency") or "USD"),
                cash=float(values.get("TotalCashValue") or 0.0),
                equity=float(values.get("NetLiquidation") or 0.0),
                buying_power=float(values.get("BuyingPower") or 0.0),
                raw=values,
            )
        except Exception as exc:
            raise BrokerAdapterError(
                "ibkr_account_failed",
                f"IBKR account snapshot failed: {exc}",
            ) from exc

    def get_positions(self) -> list[BrokerPosition]:
        self._ensure_connected()
        output: list[BrokerPosition] = []
        try:
            for item in self._ib.positions(self._account) if self._account else self._ib.positions():
                contract = item.contract
                quantity = float(item.position or 0)
                if quantity == 0:
                    continue
                output.append(
                    BrokerPosition(
                        symbol=str(contract.symbol),
                        side="long" if quantity > 0 else "short",
                        quantity=abs(quantity),
                        average_entry_price=float(item.avgCost or 0),
                        raw={
                            "symbol": contract.symbol,
                            "exchange": contract.exchange,
                            "currency": contract.currency,
                            "position": quantity,
                            "avgCost": float(item.avgCost or 0),
                        },
                    )
                )
            return output
        except Exception as exc:
            raise BrokerAdapterError(
                "ibkr_positions_failed",
                f"IBKR positions failed: {exc}",
            ) from exc

    def _ensure_connected(self) -> None:
        if self._ib is None or not self._ib.isConnected():
            raise BrokerAdapterError(
                "ibkr_not_connected",
                "IBKR adapter is not connected",
            )


def _ib_insync():
    try:
        import ib_insync
    except ImportError as exc:
        raise BrokerAdapterError(
            "ibkr_sdk_missing",
            "ib_insync is not installed",
            retryable=False,
        ) from exc
    return ib_insync


def _ensure_event_loop() -> None:
    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            raise RuntimeError("closed")
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())


def _normalize_status(value: str) -> str:
    status = value.strip().lower()
    mapping = {
        "pendingsubmit": "submitted",
        "presubmitted": "submitted",
        "submitted": "submitted",
        "filled": "filled",
        "partiallyfilled": "partially_filled",
        "cancelled": "cancelled",
        "apicancelled": "cancelled",
        "inactive": "failed",
    }
    return mapping.get(status, "submitted")


def _ibkr_symbol(value: str) -> str:
    symbol = value.upper()
    if symbol.startswith("US:"):
        symbol = symbol[3:]
    return symbol.replace(".", " ")


def _currency_for_market(market: str) -> str:
    return {"us": "USD", "hk": "HKD", "cn": "CNY"}.get(market, "USD")
