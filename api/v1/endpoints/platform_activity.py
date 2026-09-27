"""Per-user activity log endpoints for the multi-user stock platform.

记录并返回当前登录用户的浏览历史、搜索行为、操作动作等使用记录，
存储在用户专属数据库中，支持跨设备登录时自动同步。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from api.deps import require_platform_user
from src.stock_platform.user_activity import PlatformUserActivityService

router = APIRouter()


class ActivityItem(BaseModel):
    id: int
    activity_type: str
    target: Optional[str] = None
    title: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: Optional[str] = None


class ActivityListResponse(BaseModel):
    items: List[ActivityItem]
    total: int
    version: str


class ActivityCreateRequest(BaseModel):
    activity_type: str = Field(..., min_length=1, max_length=32)
    target: Optional[str] = Field(default=None, max_length=255)
    title: Optional[str] = Field(default=None, max_length=255)
    metadata: Optional[Dict[str, Any]] = None


class ActivityBatchCreateRequest(BaseModel):
    items: List[ActivityCreateRequest] = Field(..., min_length=1, max_length=200)


class ActivityBatchCreateResponse(BaseModel):
    created: int


class ActivityClearResponse(BaseModel):
    deleted: int


@router.get("", response_model=ActivityListResponse)
async def list_user_activity(
    limit: int = Query(100, ge=1, le=500),
    activity_type: Optional[str] = Query(None, max_length=32),
    actor=Depends(require_platform_user),
) -> ActivityListResponse:
    service = PlatformUserActivityService()
    user_id = int(actor.id)
    items = service.list_recent(user_id, limit=limit, activity_type=activity_type)
    version = service.version(user_id)
    return ActivityListResponse(items=items, total=len(items), version=version)


@router.post("", response_model=ActivityItem)
async def create_user_activity(
    body: ActivityCreateRequest,
    actor=Depends(require_platform_user),
) -> ActivityItem:
    service = PlatformUserActivityService()
    try:
        item = service.add(
            int(actor.id),
            activity_type=body.activity_type,
            target=body.target,
            title=body.title,
            metadata=body.metadata,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error": "validation_error", "message": str(exc)}) from exc
    return ActivityItem(**item)


@router.post("/batch", response_model=ActivityBatchCreateResponse)
async def batch_create_user_activity(
    body: ActivityBatchCreateRequest,
    actor=Depends(require_platform_user),
) -> ActivityBatchCreateResponse:
    service = PlatformUserActivityService()
    items = [item.model_dump() for item in body.items]
    created = service.add_batch(int(actor.id), items)
    return ActivityBatchCreateResponse(created=created)


@router.delete("", response_model=ActivityClearResponse)
async def clear_user_activity(
    activity_type: Optional[str] = Query(None, max_length=32),
    actor=Depends(require_platform_user),
) -> ActivityClearResponse:
    service = PlatformUserActivityService()
    deleted = service.clear(int(actor.id), activity_type=activity_type)
    return ActivityClearResponse(deleted=deleted)
