"""Point-in-time fundamental endpoints."""

from __future__ import annotations

from datetime import date
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from api.deps import require_platform_user
from src.stock_platform.fundamentals import (
    FundamentalPlatformError,
    FundamentalService,
    serialize_fundamental,
)

router = APIRouter()


class FundamentalSnapshotRequest(BaseModel):
    market: str = Field(..., min_length=2, max_length=16)
    symbol: str = Field(..., min_length=1, max_length=64)
    period_end: date
    available_at: date
    frequency: str = "quarterly"
    currency: str = Field("", max_length=16)
    source: str = Field(..., min_length=1, max_length=64)
    source_version: str = Field("", max_length=64)
    metrics: dict[str, Any] = Field(default_factory=dict)
    payload: dict[str, Any] = Field(default_factory=dict)


def _raise(exc: FundamentalPlatformError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"error": exc.code, "message": str(exc)},
    ) from exc


@router.post("")
async def upsert_fundamental_snapshot(
    body: FundamentalSnapshotRequest,
    _actor=Depends(require_platform_user),
):
    try:
        row = FundamentalService().upsert_snapshot(
            market=body.market,
            symbol=body.symbol,
            period_end=body.period_end,
            available_at=body.available_at,
            frequency=body.frequency,
            currency=body.currency,
            source=body.source,
            source_version=body.source_version,
            metrics=body.metrics,
            payload=body.payload,
        )
    except FundamentalPlatformError as exc:
        _raise(exc)
    return serialize_fundamental(row)


@router.get("/{market}/{symbol}")
async def list_fundamental_snapshots(
    market: str,
    symbol: str,
    as_of: Optional[date] = None,
    limit: int = Query(20, ge=1, le=100),
    _actor=Depends(require_platform_user),
):
    rows = FundamentalService().list_latest_as_of(
        market=market,
        symbol=symbol,
        as_of=as_of or date.today(),
        limit=limit,
    )
    return {
        "items": [serialize_fundamental(row) for row in rows],
        "total": len(rows),
    }

