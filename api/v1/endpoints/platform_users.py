"""User administration endpoints for the multi-user stock platform."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from api.deps import require_platform_user
from api.v1.schemas.platform import (
    PlatformUserCreateRequest,
    PlatformUserItem,
    PlatformUserResetPasswordRequest,
    PlatformUserUpdateRequest,
)
from src.stock_platform.users import (
    PlatformUserError,
    PlatformUserService,
    serialize_user,
)

router = APIRouter()


def _request_id(request: Request) -> str:
    return str(getattr(request.state, "request_id", "") or "")


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _raise(exc: PlatformUserError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"error": exc.code, "message": str(exc)},
    ) from exc


@router.get("", response_model=list[PlatformUserItem])
async def list_platform_users(
    actor=Depends(require_platform_user),
) -> list[PlatformUserItem]:
    try:
        users = PlatformUserService().list_users(actor=actor)
    except PlatformUserError as exc:
        _raise(exc)
    return [PlatformUserItem(**serialize_user(user)) for user in users]


@router.post("", response_model=PlatformUserItem)
async def create_platform_user(
    request: Request,
    body: PlatformUserCreateRequest,
    actor=Depends(require_platform_user),
) -> PlatformUserItem:
    try:
        user = PlatformUserService().create_user(
            actor=actor,
            username=body.username,
            password=body.password,
            role=body.role,
            display_name=body.display_name,
            email=body.email,
            request_id=_request_id(request),
            client_ip=_client_ip(request),
        )
    except PlatformUserError as exc:
        _raise(exc)
    return PlatformUserItem(**serialize_user(user))


@router.patch("/{user_id}", response_model=PlatformUserItem)
async def update_platform_user(
    user_id: int,
    request: Request,
    body: PlatformUserUpdateRequest,
    actor=Depends(require_platform_user),
) -> PlatformUserItem:
    try:
        user = PlatformUserService().update_user(
            actor=actor,
            user_id=user_id,
            role=body.role,
            status=body.status,
            display_name=body.display_name,
            email=body.email,
            request_id=_request_id(request),
            client_ip=_client_ip(request),
        )
    except PlatformUserError as exc:
        _raise(exc)
    return PlatformUserItem(**serialize_user(user))


@router.post("/{user_id}/reset-password", status_code=204)
async def reset_platform_user_password(
    user_id: int,
    request: Request,
    body: PlatformUserResetPasswordRequest,
    actor=Depends(require_platform_user),
) -> None:
    try:
        PlatformUserService().reset_password(
            actor=actor,
            user_id=user_id,
            new_password=body.new_password,
            request_id=_request_id(request),
            client_ip=_client_ip(request),
        )
    except PlatformUserError as exc:
        _raise(exc)

