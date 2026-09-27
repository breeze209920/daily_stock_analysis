"""Per-user favorites endpoints."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from api.deps import require_platform_user
from src.stock_platform.user_favorites import PlatformUserFavoritesService

router = APIRouter()


class FavoriteItem(BaseModel):
    id: int
    symbol: str
    name: Optional[str] = None
    tags: Optional[str] = None
    note: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class FavoriteListResponse(BaseModel):
    items: List[FavoriteItem]
    version: str


class FavoriteUpsertRequest(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=32)
    name: Optional[str] = Field(default=None, max_length=128)
    tags: Optional[str] = Field(default=None, max_length=512)
    note: Optional[str] = None


@router.get("", response_model=FavoriteListResponse)
async def list_user_favorites(
    actor=Depends(require_platform_user),
) -> FavoriteListResponse:
    service = PlatformUserFavoritesService()
    user_id = int(actor.id)
    items = service.list_all(user_id)
    version = service.version(user_id)
    return FavoriteListResponse(items=items, version=version)


@router.post("", response_model=FavoriteItem)
async def upsert_user_favorite(
    body: FavoriteUpsertRequest,
    actor=Depends(require_platform_user),
) -> FavoriteItem:
    service = PlatformUserFavoritesService()
    try:
        item = service.upsert(
            int(actor.id),
            symbol=body.symbol,
            name=body.name,
            tags=body.tags,
            note=body.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error": "validation_error", "message": str(exc)}) from exc
    return FavoriteItem(**item)


@router.delete("/{symbol}")
async def delete_user_favorite(
    symbol: str,
    actor=Depends(require_platform_user),
) -> Dict[str, Any]:
    service = PlatformUserFavoritesService()
    ok = service.delete(int(actor.id), symbol)
    return {"deleted": ok}


@router.delete("")
async def clear_user_favorites(
    actor=Depends(require_platform_user),
) -> Dict[str, Any]:
    service = PlatformUserFavoritesService()
    count = service.clear(int(actor.id))
    return {"deleted": count}
