"""Order intent endpoints for the stock platform."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from api.deps import require_platform_user
from api.v1.schemas.platform import OrderCreateRequest, OrderItem, OrderListResponse
from src.stock_platform.instruments import InstrumentService
from src.stock_platform.orders import (
    OrderPlatformError,
    OrderService,
    serialize_order,
)

router = APIRouter()


def _raise(exc: OrderPlatformError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"error": exc.code, "message": str(exc)},
    ) from exc


@router.get("", response_model=OrderListResponse)
async def list_orders(
    strategy_id: int | None = Query(None, ge=1),
    limit: int = Query(100, ge=1, le=500),
    actor=Depends(require_platform_user),
) -> OrderListResponse:
    service = OrderService()
    rows = service.list_orders(
        actor=actor,
        strategy_id=strategy_id,
        limit=limit,
    )
    instruments = InstrumentService(service.db)
    items = [
        OrderItem(
            **serialize_order(
                row,
                instruments.get_instrument(int(row.instrument_id)),
            )
        )
        for row in rows
    ]
    return OrderListResponse(
        items=items,
        total=len(items),
    )


@router.post("", response_model=OrderItem)
async def create_order(
    body: OrderCreateRequest,
    actor=Depends(require_platform_user),
) -> OrderItem:
    try:
        service = OrderService()
        row = service.create_intent(
            actor=actor,
            market=body.market,
            symbol=body.symbol,
            side=body.side,
            quantity=body.quantity,
            idempotency_key=body.idempotency_key,
            strategy_id=body.strategy_id,
            credential_id=body.credential_id,
            broker_id=body.broker_id,
            order_type=body.order_type,
            limit_price=body.limit_price,
            reference_price=body.reference_price,
            metadata=body.metadata,
        )
    except OrderPlatformError as exc:
        _raise(exc)
    instrument = InstrumentService(service.db).get_instrument(int(row.instrument_id))
    return OrderItem(**serialize_order(row, instrument))


@router.post("/{order_id}/cancel", status_code=204)
async def cancel_order(
    order_id: int,
    actor=Depends(require_platform_user),
) -> None:
    try:
        OrderService().cancel_order(actor=actor, order_id=order_id)
    except OrderPlatformError as exc:
        _raise(exc)
