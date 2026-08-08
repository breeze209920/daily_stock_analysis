# -*- coding: utf-8 -*-
"""Watchlist API endpoints."""

from __future__ import annotations

import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field

from api.deps import require_admin
from api.v1.errors import api_error
from api.v1.schemas.common import ErrorResponse
from src.services.watchlist_service import WatchlistService

logger = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(require_admin)])


# --------------------------------------------------------------------------- #
# Pydantic schemas                                                             #
# --------------------------------------------------------------------------- #

class WatchlistItemOut(BaseModel):
    id: int
    symbol: str
    market: Optional[str] = None
    level: str
    buy_price: Optional[float] = None
    n1_info: Optional[str] = None
    n2_info: Optional[str] = None
    note: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class WatchlistListOut(BaseModel):
    items: List[WatchlistItemOut]
    total: int


class WatchlistUpsertRequest(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=32)
    market: Optional[str] = None
    level: str = Field(default="watch", pattern="^(watch|special)$")
    buy_price: Optional[float] = Field(default=None, ge=0)
    n1_info: Optional[str] = Field(default=None, max_length=255)
    n2_info: Optional[str] = Field(default=None, max_length=255)
    note: Optional[str] = Field(default=None, max_length=512)


class WatchlistPatchRequest(BaseModel):
    level: Optional[str] = Field(default=None, pattern="^(watch|special)$")
    market: Optional[str] = None
    buy_price: Optional[float] = Field(default=None, ge=0)
    clear_buy_price: bool = False
    n1_info: Optional[str] = Field(default=None, max_length=255)
    n2_info: Optional[str] = Field(default=None, max_length=255)
    note: Optional[str] = Field(default=None, max_length=512)


class WatchlistDeleteOut(BaseModel):
    deleted: int


# --------------------------------------------------------------------------- #
# Endpoints                                                                    #
# --------------------------------------------------------------------------- #

@router.get(
    "",
    response_model=WatchlistListOut,
    responses={500: {"model": ErrorResponse}},
    summary="List all watchlist items",
)
def list_watchlist() -> WatchlistListOut:
    svc = WatchlistService()
    try:
        items = svc.list_all()
        return WatchlistListOut(
            items=[WatchlistItemOut(**item) for item in items],
            total=len(items),
        )
    except Exception as exc:
        logger.error("list_watchlist failed: %s", exc, exc_info=True)
        raise api_error(500, "internal_error", str(exc))


@router.post(
    "",
    response_model=WatchlistItemOut,
    responses={400: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
    summary="Upsert watchlist item",
)
def upsert_watchlist(request: WatchlistUpsertRequest) -> WatchlistItemOut:
    svc = WatchlistService()
    try:
        item = svc.upsert(
            symbol=request.symbol,
            level=request.level,
            market=request.market,
            buy_price=request.buy_price,
            n1_info=request.n1_info,
            n2_info=request.n2_info,
            note=request.note,
        )
        return WatchlistItemOut(**item)
    except ValueError as exc:
        raise api_error(400, "validation_error", str(exc))
    except Exception as exc:
        logger.error("upsert_watchlist failed: %s", exc, exc_info=True)
        raise api_error(500, "internal_error", str(exc))


@router.patch(
    "/{symbol}",
    response_model=WatchlistItemOut,
    responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
    summary="Patch watchlist item",
)
def patch_watchlist(
    symbol: str = Path(..., min_length=1, max_length=32),
    request: WatchlistPatchRequest = WatchlistPatchRequest(),
) -> WatchlistItemOut:
    svc = WatchlistService()
    try:
        item = svc.patch(
            symbol,
            level=request.level,
            market=request.market,
            buy_price=request.buy_price,
            clear_buy_price=request.clear_buy_price,
            n1_info=request.n1_info,
            n2_info=request.n2_info,
            note=request.note,
        )
        if item is None:
            raise api_error(404, "not_found", f"Watchlist item not found: {symbol}")
        return WatchlistItemOut(**item)
    except HTTPException:
        raise
    except ValueError as exc:
        raise api_error(400, "validation_error", str(exc))
    except Exception as exc:
        logger.error("patch_watchlist failed: %s", exc, exc_info=True)
        raise api_error(500, "internal_error", str(exc))


@router.delete(
    "/{symbol}",
    response_model=WatchlistDeleteOut,
    responses={404: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
    summary="Delete watchlist item",
)
def delete_watchlist(
    symbol: str = Path(..., min_length=1, max_length=32),
) -> WatchlistDeleteOut:
    svc = WatchlistService()
    try:
        ok = svc.delete(symbol)
        if not ok:
            raise api_error(404, "not_found", f"Watchlist item not found: {symbol}")
        return WatchlistDeleteOut(deleted=1)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("delete_watchlist failed: %s", exc, exc_info=True)
        raise api_error(500, "internal_error", str(exc))
