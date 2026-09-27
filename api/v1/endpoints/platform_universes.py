"""Point-in-time stock universe endpoints."""

from __future__ import annotations

from datetime import date
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api.deps import require_platform_user
from src.stock_platform.universes import (
    UniversePlatformError,
    UniverseService,
    serialize_universe,
)

router = APIRouter()


class UniverseMemberRequest(BaseModel):
    market: str = Field("", max_length=16)
    symbol: str = Field(..., min_length=1, max_length=64)
    name: str = Field("", max_length=160)
    weight: Optional[float] = None
    rank: Optional[int] = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class UniverseCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    market: str = Field("mixed", max_length=16)
    universe_type: str = "manual"
    code: str = Field("", max_length=96)
    members: list[UniverseMemberRequest] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class UniverseReplaceMembersRequest(BaseModel):
    members: list[UniverseMemberRequest] = Field(default_factory=list)
    as_of: Optional[date] = None


class UniverseSnapshotRequest(BaseModel):
    as_of: Optional[date] = None


def _raise(exc: UniversePlatformError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"error": exc.code, "message": str(exc)},
    ) from exc


@router.get("")
async def list_universes(actor=Depends(require_platform_user)):
    return {
        "items": UniverseService().list_universes(owner_id=int(actor.id)),
    }


@router.post("")
async def create_universe(
    body: UniverseCreateRequest,
    actor=Depends(require_platform_user),
):
    try:
        row = UniverseService().create_universe(
            owner_id=int(actor.id),
            name=body.name,
            market=body.market,
            universe_type=body.universe_type,
            code=body.code,
            members=[member.model_dump() for member in body.members],
            metadata=body.metadata,
        )
    except UniversePlatformError as exc:
        _raise(exc)
    return serialize_universe(row)


@router.get("/{universe_id}")
async def get_universe(
    universe_id: int,
    as_of: Optional[date] = None,
    actor=Depends(require_platform_user),
):
    try:
        row, members = UniverseService().get_universe(
            owner_id=int(actor.id),
            universe_id=universe_id,
            as_of=as_of,
        )
    except UniversePlatformError as exc:
        _raise(exc)
    return {
        **serialize_universe(row, member_count=len(members)),
        "members": members,
    }


@router.put("/{universe_id}/members")
async def replace_universe_members(
    universe_id: int,
    body: UniverseReplaceMembersRequest,
    actor=Depends(require_platform_user),
):
    try:
        row, members = UniverseService().replace_members(
            owner_id=int(actor.id),
            universe_id=universe_id,
            members=[member.model_dump() for member in body.members],
            as_of=body.as_of,
        )
    except UniversePlatformError as exc:
        _raise(exc)
    return {
        **serialize_universe(row, member_count=len(members)),
        "members": members,
    }


@router.post("/{universe_id}/snapshots")
async def create_universe_snapshot(
    universe_id: int,
    body: UniverseSnapshotRequest,
    actor=Depends(require_platform_user),
):
    try:
        row = UniverseService().create_snapshot(
            owner_id=int(actor.id),
            universe_id=universe_id,
            as_of=body.as_of,
        )
    except UniversePlatformError as exc:
        _raise(exc)
    return {
        "id": int(row.id),
        "universe_id": int(row.universe_id),
        "as_of": row.as_of.isoformat(),
        "content_hash": row.content_hash,
        "member_count": int(row.member_count),
    }

