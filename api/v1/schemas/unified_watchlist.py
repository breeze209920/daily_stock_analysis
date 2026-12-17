# -*- coding: utf-8 -*-
"""统一自选股门面的响应契约。"""
from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

WatchlistScope = Literal["global", "user", "config"]


class UnifiedWatchlistItem(BaseModel):
    """跨三套自选存储的最小公共字段；额外字段由各域自行透传。"""

    symbol: str
    name: Optional[str] = None
    scope: WatchlistScope
    level: Optional[str] = None
    market: Optional[str] = None
    pinned: bool = False
    version: Optional[str] = None


class UnifiedWatchlistOut(BaseModel):
    items: List[UnifiedWatchlistItem]
    total: int
    version: str
    scope: WatchlistScope


class UnifiedWatchlistMutationRequest(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=32)
    name: Optional[str] = Field(default=None, max_length=128)
    level: str = Field(default="watch", pattern="^(watch|special)$")
    market: Optional[str] = Field(default=None, max_length=16)
    pinned: Optional[bool] = None


class UnifiedWatchlistDeleteOut(BaseModel):
    deleted: int
    scope: WatchlistScope
