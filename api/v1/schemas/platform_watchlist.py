"""Schemas for the per-user platform watchlist endpoint."""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field


WatchlistLevel = Literal["watch", "special"]


class PlatformWatchlistItem(BaseModel):
    id: int
    symbol: str
    market: Optional[str] = None
    level: WatchlistLevel
    buy_price: Optional[float] = None
    n1_info: Optional[str] = None
    n2_info: Optional[str] = None
    note: Optional[str] = None
    pinned: bool = False
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class PlatformWatchlistListResponse(BaseModel):
    items: List[PlatformWatchlistItem]
    total: int
    version: str


class PlatformWatchlistUpsertRequest(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=32)
    market: Optional[str] = None
    level: WatchlistLevel = "watch"
    buy_price: Optional[float] = Field(default=None, ge=0)
    n1_info: Optional[str] = Field(default=None, max_length=255)
    n2_info: Optional[str] = Field(default=None, max_length=255)
    note: Optional[str] = Field(default=None, max_length=512)
    pinned: Optional[bool] = None


class PlatformWatchlistPatchRequest(BaseModel):
    level: Optional[WatchlistLevel] = None
    market: Optional[str] = None
    buy_price: Optional[float] = Field(default=None, ge=0)
    clear_buy_price: bool = False
    n1_info: Optional[str] = Field(default=None, max_length=255)
    n2_info: Optional[str] = Field(default=None, max_length=255)
    note: Optional[str] = Field(default=None, max_length=512)
    pinned: Optional[bool] = None


class PlatformWatchlistDeleteResponse(BaseModel):
    deleted: int


class PlatformSyncVersionResponse(BaseModel):
    """各用户数据域的版本戳，前端据此判断需要拉取哪些域。"""

    watchlist_version: str
    settings_version: str
    favorites_version: str
    activity_version: str
