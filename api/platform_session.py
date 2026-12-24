"""Shared platform-session resolution for middleware and request dependencies."""

from __future__ import annotations

import hashlib
import logging
from typing import Optional

from fastapi import Request

from src.stock_platform.models import PlatformUser
from src.stock_platform.security import SESSION_COOKIE_NAME, verify_session_token
from src.stock_platform.sessions import PlatformSessionService
from src.stock_platform.users import PlatformUserService
from src.utils.simple_ttl_cache import TTLCache

logger = logging.getLogger(__name__)  # 审计 H3 第九批：降级留痕

_UNRESOLVED = object()
_NEGATIVE = object()

# 会话解析缓存：签名校验 + 用户库查询 + 授权校验，**每个已登录请求**都要走一遍。
# 首页一次点开会并发十几个接口，全部重复做同一件事，既压库又压授权服务。
# 10 秒内复用同一份解析结果（退出登录会主动失效；管理员踢人最多晚 10 秒生效）。
_SESSION_USER_CACHE = TTLCache(ttl_seconds=10, max_entries=512)


def _token_cache_key(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def forget_platform_session(token: Optional[str]) -> None:
    """退出登录时立刻丢掉这条会话的解析缓存（不等 TTL）。"""
    if token:
        _SESSION_USER_CACHE.delete(_token_cache_key(token))


def _cache_resolution(request: Request, user: Optional[PlatformUser]) -> None:
    state = getattr(request, "state", None)
    if state is not None:
        state.platform_user = user


def has_platform_session_cookie(request: Request) -> bool:
    """Return whether the request attempted a platform-session login."""
    cookies = getattr(request, "cookies", None) or {}
    return bool((cookies.get(SESSION_COOKIE_NAME) or "").strip())


def resolve_account_license_machine_code(
    user: PlatformUser,
    request: Request,
    provided: object = "",
) -> str:
    """Resolve the license-bearing machine code owned by this account.

    Web and mobile clients can present a stale or unrelated device code. For
    license-center accounts, entitlement checks must use the account's own
    primary licensed device rather than the request hint.
    """
    from src.stock_platform.machine_identity import resolve_request_machine_code

    current = resolve_request_machine_code(request, provided)
    if getattr(user, "legacy_source", "") != "license_center":
        return current
    owned = PlatformUserService().owned_machine_codes(user)
    return owned[0] if owned else current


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
    cache_key = _token_cache_key(token) if token else ""
    if cache_key:
        hit = _SESSION_USER_CACHE.get(cache_key)
        if hit is not None:
            cached_user = None if hit is _NEGATIVE else hit
            _cache_resolution(request, cached_user)
            return cached_user

    payload = verify_session_token(token or "")
    if not payload:
        # P1-7 统一 principal：仅当无平台 cookie（token 为空）时允许管理员会话
        # 桥接平台 admin 主体；携带平台 cookie 时绝不桥接，避免身份混淆/覆盖。
        if not token:
            from src.stock_platform.admin_bridge import resolve_admin_bridge_user

            bridge_user = resolve_admin_bridge_user(request)
            if bridge_user is not None:
                _cache_resolution(request, bridge_user)
                return bridge_user
        if cache_key:
            _SESSION_USER_CACHE.set(cache_key, _NEGATIVE)
        _cache_resolution(request, None)
        return None

    user = PlatformUserService().get_user(int(payload.get("sub") or 0))
    if (
        user is None
        or user.status != "active"
        or int(payload.get("ver") or 0) != int(user.token_version or 1)
        or str(payload.get("role") or "") != str(user.role)
    ):
        if cache_key:
            _SESSION_USER_CACHE.set(cache_key, _NEGATIVE)
        _cache_resolution(request, None)
        return None
    if not session_payload_is_active(payload):
        if cache_key:
            _SESSION_USER_CACHE.set(cache_key, _NEGATIVE)
        _cache_resolution(request, None)
        return None

    try:
        PlatformUserService().ensure_user_access(user)
        from src.stock_platform.license_guard import PlatformLicenseGuard

        machine_code = resolve_account_license_machine_code(
            user,
            request,
            payload.get("machine", ""),
        )
        PlatformLicenseGuard().verify(user, machine_code=machine_code)
    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
        logger.debug("会话缓存键解析失败（按未登录处理）")
        if cache_key:
            _SESSION_USER_CACHE.set(cache_key, _NEGATIVE)
        _cache_resolution(request, None)
        return None

    if cache_key:
        _SESSION_USER_CACHE.set(cache_key, user)
    _cache_resolution(request, user)
    return user
