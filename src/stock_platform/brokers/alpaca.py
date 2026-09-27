"""Alpaca REST broker adapter for US equities."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit, urlunsplit

import requests

from src.stock_platform.brokers.base import (
    BrokerAccount,
    BrokerAdapterError,
    BrokerOrderRequest,
    BrokerOrderResult,
    BrokerPosition,
)


class AlpacaEquityBrokerAdapter:
    broker_id = "alpaca"

    def __init__(self):
        self._api_key = ""
        self._secret_key = ""
        self._base_url = ""
        self._account_id = ""
        self._session = requests.Session()

    def connect(self, config: dict[str, Any]) -> None:
        api_key = str(config.get("api_key") or config.get("apiKey") or "").strip()
        secret_key = str(
            config.get("secret_key") or config.get("secretKey") or ""
        ).strip()
        if not api_key or not secret_key:
            raise BrokerAdapterError(
                "alpaca_credentials_missing",
                "Alpaca API key and secret are required",
            )
        base_url = _normalize_base_url(
            str(config.get("base_url") or config.get("baseUrl") or ""),
            api_key=api_key,
        )
        self._api_key = api_key
        self._secret_key = secret_key
        self._base_url = base_url
        self._session.headers.update(
            {
                "APCA-API-KEY-ID": api_key,
                "APCA-API-SECRET-KEY": secret_key,
                "Accept": "application/json",
            }
        )
        account = self._request("GET", "/v2/account")
        self._account_id = str(account.get("id") or "")

    def submit_order(self, request: BrokerOrderRequest) -> BrokerOrderResult:
        payload: dict[str, Any] = {
            "symbol": request.symbol.replace(".", "."),
            "qty": str(request.quantity),
            "side": request.side.lower(),
            "type": request.order_type.lower(),
            "time_in_force": "day",
            "client_order_id": request.client_order_id,
        }
        if request.order_type == "limit":
            payload["limit_price"] = str(request.limit_price)
        response = self._request("POST", "/v2/orders", json=payload)
        status = _normalize_order_status(str(response.get("status") or "submitted"))
        filled_quantity = _number(response.get("filled_qty")) or 0.0
        average_price = _number(response.get("filled_avg_price")) or 0.0
        broker_order_id = str(response.get("id") or "")
        return BrokerOrderResult(
            status=status,
            broker_order_id=broker_order_id,
            filled_quantity=filled_quantity,
            average_fill_price=average_price,
            fill_id=f"{broker_order_id}:{filled_quantity}" if broker_order_id and filled_quantity else "",
            raw=response,
        )

    def get_order(self, broker_order_id: str) -> BrokerOrderResult:
        response = self._request("GET", f"/v2/orders/{broker_order_id}")
        status = _normalize_order_status(str(response.get("status") or "submitted"))
        filled_quantity = _number(response.get("filled_qty")) or 0.0
        average_price = _number(response.get("filled_avg_price")) or 0.0
        return BrokerOrderResult(
            status=status,
            broker_order_id=str(response.get("id") or broker_order_id),
            filled_quantity=filled_quantity,
            average_fill_price=average_price,
            fill_id=(
                f"{broker_order_id}:{filled_quantity}"
                if filled_quantity
                else ""
            ),
            raw=response,
        )

    def cancel_order(self, broker_order_id: str) -> bool:
        self._request("DELETE", f"/v2/orders/{broker_order_id}")
        return True

    def get_account(self) -> BrokerAccount:
        payload = self._request("GET", "/v2/account")
        return BrokerAccount(
            account_id=str(payload.get("id") or self._account_id),
            currency=str(payload.get("currency") or "USD"),
            cash=_number(payload.get("cash")) or 0.0,
            equity=_number(payload.get("equity")) or 0.0,
            buying_power=_number(payload.get("buying_power")) or 0.0,
            raw=payload,
        )

    def get_positions(self) -> list[BrokerPosition]:
        payload = self._request("GET", "/v2/positions")
        if not isinstance(payload, list):
            raise BrokerAdapterError(
                "alpaca_positions_invalid",
                "Alpaca returned an invalid positions payload",
            )
        positions: list[BrokerPosition] = []
        for row in payload:
            quantity = _number(row.get("qty")) or 0.0
            if quantity == 0:
                continue
            positions.append(
                BrokerPosition(
                    symbol=str(row.get("symbol") or "").upper(),
                    side="long" if quantity > 0 else "short",
                    quantity=abs(quantity),
                    average_entry_price=_number(row.get("avg_entry_price")) or 0.0,
                    market_price=_number(row.get("current_price")) or 0.0,
                    unrealized_pnl=_number(row.get("unrealized_pl")) or 0.0,
                    raw=row,
                )
            )
        return positions

    def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
    ):
        if not self._base_url:
            raise BrokerAdapterError(
                "alpaca_not_connected",
                "Alpaca adapter is not connected",
            )
        try:
            response = self._session.request(
                method,
                f"{self._base_url}{path}",
                json=json,
                timeout=15,
            )
        except Exception as exc:
            raise BrokerAdapterError(
                "alpaca_network_error",
                f"Alpaca request failed: {exc}",
                retryable=True,
            ) from exc
        if response.status_code >= 400:
            message = _response_error(response)
            raise BrokerAdapterError(
                f"alpaca_http_{response.status_code}",
                message,
                retryable=response.status_code == 429 or response.status_code >= 500,
                raw={"status_code": response.status_code},
            )
        if response.status_code == 204 or not response.content:
            return {}
        try:
            return response.json()
        except ValueError as exc:
            raise BrokerAdapterError(
                "alpaca_invalid_json",
                "Alpaca returned invalid JSON",
                retryable=True,
            ) from exc


def _normalize_base_url(value: str, *, api_key: str) -> str:
    raw = value.strip()
    if not raw:
        raw = (
            "https://paper-api.alpaca.markets"
            if api_key.upper().startswith("PK")
            else "https://api.alpaca.markets"
        )
    if "://" not in raw:
        raw = "https://" + raw
    parts = urlsplit(raw)
    path = (parts.path or "").rstrip("/")
    if path.lower() == "/v2":
        path = ""
    return urlunsplit((parts.scheme or "https", parts.netloc, path, "", "")).rstrip("/")


def _normalize_order_status(value: str) -> str:
    status = value.strip().lower()
    mapping = {
        "new": "submitted",
        "accepted": "submitted",
        "pending_new": "submitted",
        "partially_filled": "partially_filled",
        "filled": "filled",
        "canceled": "cancelled",
        "cancelled": "cancelled",
        "rejected": "failed",
        "expired": "expired",
    }
    return mapping.get(status, status or "submitted")


def _response_error(response: requests.Response) -> str:
    try:
        payload = response.json()
        return str(payload.get("message") or payload)
    except ValueError:
        return response.text[:500] or f"Alpaca HTTP {response.status_code}"


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
