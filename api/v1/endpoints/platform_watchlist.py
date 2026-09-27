"""Per-user watchlist endpoints for the multi-user stock platform.

每个登录用户拥有独立的监控列表，数据存储在用户专属数据库中，
支持跨设备登录时自动同步。旧的全局 /api/v1/watchlist（管理员级）保留不动。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Path

from api.deps import require_platform_user
from api.v1.schemas.platform_watchlist import (
    PlatformWatchlistDeleteResponse,
    PlatformWatchlistItem,
    PlatformWatchlistListResponse,
    PlatformWatchlistPatchRequest,
    PlatformWatchlistUpsertRequest,
)
from src.stock_platform.user_watchlist import PlatformUserWatchlistService

router = APIRouter()


@router.get("", response_model=PlatformWatchlistListResponse)
async def list_user_watchlist(
    actor=Depends(require_platform_user),
) -> PlatformWatchlistListResponse:
    """返回当前登录用户的监控列表及版本戳。"""
    service = PlatformUserWatchlistService()
    user_id = int(actor.id)
    items = service.list_all(user_id)
    version = service.version(user_id)
    return PlatformWatchlistListResponse(
        items=[PlatformWatchlistItem(**item) for item in items],
        total=len(items),
        version=version,
    )


@router.post("", response_model=PlatformWatchlistItem)
async def upsert_user_watchlist(
    body: PlatformWatchlistUpsertRequest,
    actor=Depends(require_platform_user),
) -> PlatformWatchlistItem:
    service = PlatformUserWatchlistService()
    try:
        item = service.upsert(
            int(actor.id),
            symbol=body.symbol,
            level=body.level,
            market=body.market,
            buy_price=body.buy_price,
            n1_info=body.n1_info,
            n2_info=body.n2_info,
            note=body.note,
            pinned=body.pinned,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error": "validation_error", "message": str(exc)}) from exc
    return PlatformWatchlistItem(**item)


@router.patch("/{symbol}", response_model=PlatformWatchlistItem)
async def patch_user_watchlist(
    symbol: str = Path(..., min_length=1, max_length=32),
    body: PlatformWatchlistPatchRequest = PlatformWatchlistPatchRequest(),
    actor=Depends(require_platform_user),
) -> PlatformWatchlistItem:
    service = PlatformUserWatchlistService()
    item = service.patch(
        int(actor.id),
        symbol,
        level=body.level,
        market=body.market,
        buy_price=body.buy_price,
        clear_buy_price=body.clear_buy_price,
        n1_info=body.n1_info,
        n2_info=body.n2_info,
        note=body.note,
        pinned=body.pinned,
    )
    if item is None:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"监控列表中不存在: {symbol}"})
    return PlatformWatchlistItem(**item)


@router.delete("/{symbol}", response_model=PlatformWatchlistDeleteResponse)
async def delete_user_watchlist(
    symbol: str = Path(..., min_length=1, max_length=32),
    actor=Depends(require_platform_user),
) -> PlatformWatchlistDeleteResponse:
    service = PlatformUserWatchlistService()
    ok = service.delete(int(actor.id), symbol)
    if not ok:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"监控列表中不存在: {symbol}"})
    return PlatformWatchlistDeleteResponse(deleted=1)
