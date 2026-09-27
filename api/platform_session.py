"""Shared platform-session resolution for middleware and request dependencies."""

from __future__ import annotations

from typing import Optional

from fastapi import Request

from src.stock_platform.models import PlatformUser
from src.stock_platform.security import SESSION_COOKIE_NAME, verify_session_token
from src.stock_platform.sessions import PlatformSessionService
from src.stock_platform.users import PlatformUserService

_UNRESOLVED = object()


def _cache_resolution(request: Request, user: Optional[PlatformUser]) -> None:
    state = getattr(request, "state", None)
    if state is not None:
        state.platform_user = user


def has_platform_session_cookie(request: Request) -> bool:
    """Return whether the request attempted a platform-session login."""
    cookies = getattr(request, "cookies", None) or {}
    return bool((cookies.get(SESSION_COOKIE_NAME) or "").strip())


def session_payload_is_active(payload: Optional[dict]) -> bool:
    """Validate the per-login session identifier encoded in a signed token."""
    if not isinstance(payload, dict):
        return False
    user_id = int(payload.get("sub") or 0)
    token_version = int(payload.get("ver") or 0)
    service = PlatformSessionService()
    session_id = str(payload.get("sid") or "").strip()
    if session_id:
        return service.validate(
            session_id=session_id,
            user_id=user_id,
            token_version=token_version,
        )
    # Legacy cookies issued before session tracking are accepted only while the
    # account has no tracked sessions yet. The first new login establishes the
    # tracked session set and naturally retires the legacy cookie.
    return not service.has_active_sessions(user_id=user_id)


def resolve_platform_user(request: Request) -> Optional[PlatformUser]:
    """Resolve a fully valid platform user, caching the result on the request."""
    state = getattr(request, "state", None)
    cached = getattr(state, "platform_user", _UNRESOLVED) if state is not None else _UNRESOLVED
    if cached is not _UNRESOLVED:
        return cached

    cookies = getattr(request, "cookies", None) or {}
    token = cookies.get(SESSION_COOKIE_NAME)
    payload = verify_session_token(token or "")
    if not payload:
        _cache_resolution(request, None)
        return None

    user = PlatformUserService().get_user(int(payload.get("sub") or 0))
    if (
        user is None
        or user.status != "active"
        or int(payload.get("ver") or 0) != int(user.token_version or 1)
        or str(payload.get("role") or "") != str(user.role)
    ):
        _cache_resolution(request, None)
        return None
    if not session_payload_is_active(payload):
        _cache_resolution(request, None)
        return None

    try:
        PlatformUserService().ensure_user_access(user)
        from src.stock_platform.license_guard import PlatformLicenseGuard
        from src.stock_platform.machine_identity import resolve_request_machine_code

        machine_code = resolve_request_machine_code(
            request,
            payload.get("machine", ""),
        )
        PlatformLicenseGuard().verify(user, machine_code=machine_code)
    except Exception:
        _cache_resolution(request, None)
        return None

    _cache_resolution(request, user)
    return user
