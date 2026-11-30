"""Trusted server-to-server stock member administration for the registration machine."""

from __future__ import annotations

import hmac
import logging
import os

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel

from api.v1.schemas.platform import PlatformUserResetPasswordRequest
from src.stock_platform.license_guard import PlatformLicenseGuard
from src.stock_platform.sessions import (
    MAX_SESSIONS,
    MIN_SESSIONS,
    PlatformSessionService,
    normalize_session_limit,
)
from src.stock_platform.users import (
    PlatformUserError,
    PlatformUserService,
    serialize_user,
)

router = APIRouter()
logger = logging.getLogger(__name__)  # 审计 H3 第三批：授权探测降级留痕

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


class InternalStockMemberSessionLimitRequest(BaseModel):
    max_sessions: int


class InternalStockMemberSessionLimitResponse(BaseModel):
    user_id: int
    max_sessions: int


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


def _authorized_sessions(user, machine_code: str, override: int | None = None) -> int:
    if override is not None:
        return normalize_session_limit(override)
    if not machine_code or user.legacy_source == "trial":
        return 1
    try:
        resolution = PlatformLicenseGuard().resolve_entitlement(
            user,
            current_machine_code=machine_code,
        )
        if resolution.valid:
            return _license_max_sessions(resolution.payload)
    except Exception as exc:  # noqa: BLE001 - 授权探测降级留痕（审计 H3 第三批）
        logger.debug("会话上限许可证解析失败（按默认 1 处理）: %s", exc)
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
        override = sessions.session_limit_override(user_id=int(user.id))
        rows.append(
            InternalStockMemberItem(
                **payload,
                machine_code=machine_code,
                session_active=active_session_count > 0,
                active_session_count=active_session_count,
                max_sessions=_authorized_sessions(user, machine_code, override),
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


@router.patch(
    "/platform/users/{user_id}/max-sessions",
    response_model=InternalStockMemberSessionLimitResponse,
    dependencies=[Depends(require_internal_bridge_token)],
)
async def update_stock_member_max_sessions(
    user_id: int,
    body: InternalStockMemberSessionLimitRequest,
) -> InternalStockMemberSessionLimitResponse:
    if body.max_sessions < MIN_SESSIONS or body.max_sessions > MAX_SESSIONS:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "invalid_max_sessions",
                "message": (
                    f"max_sessions must be between {MIN_SESSIONS} and {MAX_SESSIONS}"
                ),
            },
        )
    if PlatformUserService().get_user(user_id) is None:
        raise HTTPException(
            status_code=404,
            detail={"error": "user_not_found", "message": "Member not found"},
        )
    applied = PlatformSessionService().set_session_limit_override(
        user_id=user_id,
        max_sessions=body.max_sessions,
    )
    return InternalStockMemberSessionLimitResponse(
        user_id=user_id,
        max_sessions=applied,
    )
