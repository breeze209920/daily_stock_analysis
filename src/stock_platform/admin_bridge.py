"""管理员会话 → 平台管理员主体桥接（P1-7 双身份统一）。

背景与目标
──────────
双开模式下，中间件放行有效管理员会话，但平台用户域接口
（``require_platform_user`` / 端点内 ``resolve_platform_user``）仍要求平台主体，
导致合法管理员收到 16 个 401 ``platform_unauthorized``。

本模块提供**显式、可关闭、零身份混淆**的主体映射：把已通过 ``verify_session``
校验的本机管理员会话映射为平台库中 ``role='admin'`` 的主体，使用户侧权限语义
（RBAC role、``user.id`` 个人数据隔离、``user_data_scope``）完全沿用平台原生模型。

安全边界（缺一不可）
────────────────────
1. 开关 ``PLATFORM_ADMIN_SESSION_BRIDGE`` 未显式关闭（默认开启）；
2. 平台库模式启用由调用方（``resolve_platform_user``）保证；
3. 本机管理员认证已启用（``is_auth_enabled()``）且请求管理员 cookie 校验通过；
4. 请求**没有**平台会话 cookie —— 绝不覆盖有效/失效的平台会话，绝不把平台子账户
   升级为 admin，也绝不制造「平台 cookie 失效但降级成管理员」的身份混淆。

权限与数据隔离：桥接返回的是平台库中真实的 ``PlatformUser``（role='admin'），
``bind_user_data_scope(user.id)`` 绑定到该主体自己的个人数据空间，不映射、
也不读取任何普通平台用户的数据。请求方已通过本机管理员密码会话认证，权限
等级本不低于平台 admin，不引入提权。桥接不触发外部许可证机器码校验（本机
管理员凭据本身即根信任），但要求目标主体 ``status == 'active'``。
"""

from __future__ import annotations

import logging
import os
import secrets
from typing import Optional

from fastapi import Request
from sqlalchemy import select

from src.auth import COOKIE_NAME, is_auth_enabled, verify_session
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.models import PlatformUser
from src.stock_platform.security import hash_password
from src.stock_platform.users import PlatformUserService
from src.utils.simple_ttl_cache import TTLCache

logger = logging.getLogger(__name__)

BRIDGE_ENABLED_ENV = "PLATFORM_ADMIN_SESSION_BRIDGE"
BRIDGE_USERNAME = "__admin_session_bridge__"
BRIDGE_LEGACY_SOURCE = "admin_session_bridge"

# 桥接结果缓存：避免每个请求都查库（与 _SESSION_USER_CACHE 的 TTL 量级一致）。
_BRIDGE_CACHE_TTL_SEC = 30.0
_BRIDGE_NEG_CACHE_TTL_SEC = 5.0
_BRIDGE_CACHE_KEY = "principal"
_BRIDGE_CACHE = TTLCache(ttl_seconds=_BRIDGE_CACHE_TTL_SEC, max_entries=4)
_BRIDGE_NEG_CACHE = TTLCache(ttl_seconds=_BRIDGE_NEG_CACHE_TTL_SEC, max_entries=4)


def is_admin_bridge_enabled() -> bool:
    """默认开启；显式设为 0/false/no/off 时关闭，退回原「双登录」语义。"""
    raw = os.getenv(BRIDGE_ENABLED_ENV, "true").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _load_or_create_bridge_principal() -> Optional[PlatformUser]:
    """优先复用平台已有 active admin；无则幂等创建专用系统主体。"""
    service = PlatformUserService()
    db: StockPlatformDatabase = service.db
    with db.session() as session:
        existing = session.scalars(
            select(PlatformUser)
            .where(PlatformUser.role == "admin", PlatformUser.status == "active")
            .order_by(PlatformUser.id.asc())
            .limit(1)
        ).first()
        if existing is not None:
            # 触发只读属性加载（session 退出后仍可安全访问 id/role 等字段）
            _ = (existing.id, existing.username, existing.role, existing.status)
            return existing

    # 平台库无任何 admin：创建不可通过密码登录的专用主体（密码哈希随机且无人知晓）。
    try:
        with db.transaction(immediate=True) as session:
            # 事务内二次检查，避免并发请求重复创建
            existing_id = session.scalars(
                select(PlatformUser.id)
                .where(PlatformUser.role == "admin", PlatformUser.status == "active")
                .order_by(PlatformUser.id.asc())
                .limit(1)
            ).first()
            if existing_id is None:
                user = PlatformUser(
                    username=BRIDGE_USERNAME,
                    password_hash=hash_password(secrets.token_urlsafe(32)),
                    role="admin",
                    status="active",
                    display_name="系统管理员(管理员会话桥接)",
                    email="",
                    must_change_password=False,
                    legacy_source=BRIDGE_LEGACY_SOURCE,
                )
                session.add(user)
                session.flush()
                new_id = int(user.id)
                service._audit(
                    session,
                    user_id=new_id,
                    action="admin_session_bridge_principal_created",
                    target_type="user",
                    target_id=str(new_id),
                    details={"source": "admin_session_bridge", "username": BRIDGE_USERNAME},
                )
            else:
                new_id = int(existing_id)
        logger.info("[AdminBridge] 已就绪管理员桥接主体 id=%s", new_id)
    except Exception as exc:  # noqa: BLE001 - 并发唯一约束冲突时回退重查
        logger.debug("[AdminBridge] 桥接主体创建并发冲突或失败，回退重查: %s", exc)

    # 只读 session 重新加载，避免 expire_on_commit 导致 detached 属性访问失败。
    with db.session() as session:
        user = session.scalars(
            select(PlatformUser)
            .where(PlatformUser.role == "admin", PlatformUser.status == "active")
            .order_by(PlatformUser.id.asc())
            .limit(1)
        ).first()
        if user is not None:
            _ = (user.id, user.username, user.role, user.status)
        return user


def _get_bridge_principal() -> Optional[PlatformUser]:
    cached = _BRIDGE_CACHE.get(_BRIDGE_CACHE_KEY)
    if cached is not None:
        return cached
    if _BRIDGE_NEG_CACHE.get(_BRIDGE_CACHE_KEY) is not None:
        return None
    user = _load_or_create_bridge_principal()
    if user is None:
        _BRIDGE_NEG_CACHE.set(_BRIDGE_CACHE_KEY, True)
        return None
    _BRIDGE_CACHE.set(_BRIDGE_CACHE_KEY, user)
    return user


def clear_admin_bridge_cache() -> None:
    """清理桥接主体缓存（测试隔离与运维热更新使用）。"""
    _BRIDGE_CACHE.delete(_BRIDGE_CACHE_KEY)
    _BRIDGE_NEG_CACHE.delete(_BRIDGE_CACHE_KEY)


def resolve_admin_bridge_user(request: Request) -> Optional[PlatformUser]:
    """在满足全部安全边界时，把管理员会话映射为平台 admin 主体；否则返回 None。

    绝不抛异常：任何桥接异常都 fail-safe 回退为 None（走原有未登录语义），
    保证主链路不被桥接故障拖垮。
    """
    try:
        if not is_admin_bridge_enabled():
            return None
        if not is_auth_enabled():
            return None
        cookies = getattr(request, "cookies", None) or {}
        # 身份混淆护栏：只要携带了平台 cookie（无论有效或失效），一律不桥接。
        from src.stock_platform.security import SESSION_COOKIE_NAME

        if (cookies.get(SESSION_COOKIE_NAME) or "").strip():
            return None
        admin_cookie = cookies.get(COOKIE_NAME)
        if not admin_cookie or not verify_session(admin_cookie):
            return None
        return _get_bridge_principal()
    except Exception as exc:  # noqa: BLE001 - fail-safe 降级不阻断主链路
        logger.warning("[AdminBridge] 管理员会话桥接解析异常，回退原鉴权语义: %s", exc)
        return None
