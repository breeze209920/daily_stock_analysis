"""Trusted server-to-server stock member administration for the registration machine."""

from __future__ import annotations

import hmac
import os

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel

from api.v1.schemas.platform import PlatformUserResetPasswordRequest
from src.stock_platform.license_guard import PlatformLicenseGuard
from src.stock_platform.sessions import PlatformSessionService, normalize_session_limit
from src.stock_platform.users import (
    PlatformUserError,
    PlatformUserService,
    serialize_user,
)

router = APIRouter()

BRIDGE_TOKEN_ENV = "STOCK_PLATFORM_ADMIN_BRIDGE_TOKEN"
BRIDGE_TOKEN_HEADER = "X-Internal-Bridge-Token"


class InternalStockMemberItem(BaseModel):
    id: int
    username: str
    display_name: str = ""
    email: str = ""
    role: str
    status: str
    must_change_password: bool = False
    last_login_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    machine_code: str = ""
    session_active: bool = False
    active_session_count: int = 0
    max_sessions: int = 1


def require_internal_bridge_token(
    token: str | None = Header(default=None, alias=BRIDGE_TOKEN_HEADER),
) -> None:
    expected = (os.getenv(BRIDGE_TOKEN_ENV) or "").strip()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "bridge_not_configured",
                "message": f"{BRIDGE_TOKEN_ENV} is not configured",
            },
        )
    supplied = (token or "").strip()
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(
            status_code=401,
            detail={"error": "invalid_bridge_token", "message": "Invalid bridge token"},
        )


def _request_id(request: Request) -> str:
    return str(getattr(request.state, "request_id", "") or "")


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _raise(exc: PlatformUserError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"error": exc.code, "message": str(exc)},
    ) from exc


def _license_max_sessions(payload: object) -> int:
    if not isinstance(payload, dict):
        return 1
    lowered = {str(key).lower(): value for key, value in payload.items()}
    license_info = lowered.get("licenseinfo")
    source = license_info if isinstance(license_info, dict) else payload
    value = (
        source.get("MaxSessions")
        if "MaxSessions" in source
        else {str(key).lower(): value for key, value in source.items()}.get(
            "maxsessions",
            1,
        )
    )
    return normalize_session_limit(value)


def _authorized_sessions(user, machine_code: str) -> int:
    if not machine_code or user.legacy_source == "trial":
        return 1
    try:
        resolution = PlatformLicenseGuard().resolve_entitlement(
            user,
            current_machine_code=machine_code,
        )
        if resolution.valid:
            return _license_max_sessions(resolution.payload)
    except Exception:
        pass
    return 1


@router.get(
    "/platform/users",
    response_model=list[InternalStockMemberItem],
    dependencies=[Depends(require_internal_bridge_token)],
)
async def list_stock_members(
    query: str = "",
    include_trials: bool = False,
    limit: int = 500,
) -> list[InternalStockMemberItem]:
    service = PlatformUserService()
    sessions = PlatformSessionService()
    rows: list[InternalStockMemberItem] = []
    for user in service.list_users_for_admin_bridge(
        query=query,
        include_trials=include_trials,
        limit=limit,
    ):
        payload = serialize_user(user)
        machine_code = service.primary_device_machine_code(user)
        token_version = int(user.token_version or 1)
        active_session_count = sessions.online_session_count(
            user_id=int(user.id),
            token_version=token_version,
        )
        rows.append(
            InternalStockMemberItem(
                **payload,
                machine_code=machine_code,
                session_active=active_session_count > 0,
                active_session_count=active_session_count,
                max_sessions=_authorized_sessions(user, machine_code),
            )
        )
    return rows


@router.post(
    "/platform/users/{user_id}/reset-password",
    status_code=204,
    dependencies=[Depends(require_internal_bridge_token)],
)
async def reset_stock_member_password(
    user_id: int,
    request: Request,
    body: PlatformUserResetPasswordRequest,
) -> Response:
    try:
        PlatformUserService().reset_password_for_admin_bridge(
            user_id=user_id,
            new_password=body.new_password,
            request_id=_request_id(request),
            client_ip=_client_ip(request),
        )
    except PlatformUserError as exc:
        _raise(exc)
    return Response(status_code=204)
