"""Instrument catalog endpoints for the stock platform."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from api.deps import require_platform_user
from api.v1.schemas.platform import (
    InstrumentEnsureRequest,
    InstrumentItem,
    InstrumentSearchResponse,
)
from src.stock_platform.instruments import InstrumentResolverError, InstrumentService

router = APIRouter()


def _serialize(row) -> InstrumentItem:
    return InstrumentItem(
        id=int(row.id),
        market=row.market,
        exchange=row.exchange,
        symbol=row.symbol,
        name=row.name,
        asset_class=row.asset_class,
        currency=row.currency,
        timezone=row.timezone,
        is_active=bool(row.is_active),
        is_hot=bool(row.is_hot),
    )


@router.get("/search", response_model=InstrumentSearchResponse)
async def search_instruments(
    q: str = Query("", max_length=160),
    market: str = Query("", max_length=16),
    limit: int = Query(20, ge=1, le=100),
    _actor=Depends(require_platform_user),
) -> InstrumentSearchResponse:
    rows = InstrumentService().search(query=q, market=market, limit=limit)
    return InstrumentSearchResponse(items=[_serialize(row) for row in rows], total=len(rows))


@router.post("", response_model=InstrumentItem)
async def ensure_instrument(
    body: InstrumentEnsureRequest,
    _actor=Depends(require_platform_user),
) -> InstrumentItem:
    try:
        row = InstrumentService().ensure_instrument(
            market=body.market,
            symbol=body.symbol,
            name=body.name,
            asset_class=body.asset_class,
            metadata=body.metadata,
        )
    except InstrumentResolverError as exc:
        raise HTTPException(
            status_code=422,
            detail={"error": "invalid_instrument", "message": str(exc)},
        ) from exc
    return _serialize(row)
