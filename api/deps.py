# -*- coding: utf-8 -*-
"""
===================================
API 依赖注入模块
===================================

职责：
1. 提供数据库 Session 依赖
2. 提供配置依赖
3. 提供服务层依赖
"""

from typing import Generator, Optional

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from api.platform_session import (
    has_platform_session_cookie,
    resolve_platform_user,
    session_payload_is_active,
)
from src.auth import COOKIE_NAME, is_auth_enabled, verify_session
from src.config import Config, get_config
from src.services.runtime_scheduler import RuntimeSchedulerService
from src.services.system_config_service import SystemConfigService
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.models import PlatformUser
from src.stock_platform.security import SESSION_COOKIE_NAME, verify_session_token
from src.stock_platform.users import PlatformUserService
from src.storage import DatabaseManager


def require_admin(request: Request) -> None:
    """Check if admin authentication is valid."""
    if resolve_platform_user(request) is not None:
        return
    if has_platform_session_cookie(request):
        raise HTTPException(
            status_code=401,
            detail={
                "error": "platform_session_invalid",
                "message": "平台登录状态已失效，请重新登录或激活",
            },
        )
    if not is_auth_enabled():
        return
    cookie_val = request.cookies.get(COOKIE_NAME)
    if not cookie_val or not verify_session(cookie_val):
        raise HTTPException(
            status_code=401,
            detail={"error": "unauthorized", "message": "Valid admin session required"},
        )


def get_db() -> Generator[Session, None, None]:
    """
    获取数据库 Session 依赖

    使用 FastAPI 依赖注入机制，确保请求结束后自动关闭 Session

    Yields:
        Session: SQLAlchemy Session 对象

    Example:
        @router.get("/items")
        async def get_items(db: Session = Depends(get_db)):
            ...
    """
    db_manager = DatabaseManager.get_instance()
    session = db_manager.get_session()
    try:
        yield session
    finally:
        session.close()


def get_config_dep(request: Request) -> Config:
    """
    获取配置依赖

    Returns:
        Config: 配置单例对象
    """
    get_platform_actor_optional(request)
    return get_config()


def get_platform_actor_optional(request: Request) -> Optional[PlatformUser]:
    """Resolve a platform session without requiring one for legacy admin mode."""
    return resolve_platform_user(request)


def get_database_manager() -> DatabaseManager:
    """
    获取数据库管理器依赖

    Returns:
        DatabaseManager: 数据库管理器单例对象
    """
    return DatabaseManager.get_instance()


def get_system_config_service(request: Request) -> SystemConfigService:
    """Get app-lifecycle shared SystemConfigService instance."""
    actor = get_platform_actor_optional(request)
    is_auth_path = request.url.path.startswith("/api/v1/auth/")
    if actor is None and not is_auth_path and has_platform_session_cookie(request):
        raise HTTPException(
            status_code=401,
            detail={
                "error": "platform_session_invalid",
                "message": "平台登录状态已失效，请重新登录或激活",
            },
        )
    if actor is not None and not is_auth_path:
        from src.stock_platform.user_system_config import (
            PlatformUserSystemConfigService,
        )

        return PlatformUserSystemConfigService(int(actor.id))
    service = getattr(request.app.state, "system_config_service", None)
    if service is None:
        service = SystemConfigService()
        request.app.state.system_config_service = service
    return service


def get_runtime_scheduler_service(request: Request) -> RuntimeSchedulerService:
    """Get app-lifecycle shared RuntimeSchedulerService instance."""
    service = getattr(request.app.state, "runtime_scheduler_service", None)
    if service is None:
        service = RuntimeSchedulerService()
        request.app.state.runtime_scheduler_service = service
    return service


def get_platform_database() -> StockPlatformDatabase:
    """Return the isolated stock trading database manager."""
    return StockPlatformDatabase.get_instance()


def require_platform_user(request: Request) -> PlatformUser:
    """Resolve a valid, active multi-user platform session."""
    resolved = resolve_platform_user(request)
    if resolved is not None:
        return resolved

    token = request.cookies.get(SESSION_COOKIE_NAME)
    payload = verify_session_token(token or "")
    if not payload:
        raise HTTPException(
            status_code=401,
            detail={
                "error": "platform_unauthorized",
                "message": "Valid platform session required",
            },
        )

    user = PlatformUserService().get_user(int(payload.get("sub") or 0))
    if user is None or user.status != "active":
        raise HTTPException(
            status_code=401,
            detail={
                "error": "platform_user_inactive",
                "message": "Platform user is unavailable",
            },
        )
    if int(payload.get("ver") or 0) != int(user.token_version or 1):
        raise HTTPException(
            status_code=401,
            detail={
                "error": "platform_session_expired",
                "message": "Platform session has been invalidated",
            },
        )
    if not session_payload_is_active(payload):
        raise HTTPException(
            status_code=401,
            detail={
                "error": "platform_session_expired",
                "message": "Platform session has been replaced or expired",
            },
        )
    if str(payload.get("role") or "") != str(user.role):
        raise HTTPException(
            status_code=401,
            detail={
                "error": "platform_session_stale",
                "message": "Platform session permissions changed",
            },
        )
    try:
        PlatformUserService().ensure_user_access(user)
        from src.stock_platform.license_guard import PlatformLicenseGuard
        from src.stock_platform.machine_identity import resolve_request_machine_code

        machine_code = resolve_request_machine_code(
            request,
            payload.get("machine", ""),
        )
        PlatformLicenseGuard().verify(user, machine_code=machine_code)
    except Exception as exc:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "platform_access_expired",
                "message": str(exc),
            },
        ) from exc
    return user


def require_platform_roles(*allowed_roles: str):
    """Build a FastAPI dependency requiring one of the supplied roles."""
    allowed = frozenset(allowed_roles)

    def _dependency(user: PlatformUser = Depends(require_platform_user)) -> PlatformUser:
        if user.role not in allowed:
            raise HTTPException(
                status_code=403,
                detail={
                    "error": "platform_forbidden",
                    "message": "Insufficient platform permissions",
                },
            )
        return user

    return _dependency
