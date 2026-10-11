"""Request-scoped binding for one platform user's private data store."""

from __future__ import annotations

import os
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Any, Iterator, Optional


_USER_SESSION_PREFIX = "platform_user_{user_id}:"
_current_user_id: ContextVar[Optional[int]] = ContextVar(
    "stock_platform_user_data_user_id",
    default=None,
)
_current_user_config: ContextVar[Optional[tuple[int, Any]]] = ContextVar(
    "stock_platform_user_data_config",
    default=None,
)

# ── 进程级用户配置缓存 ──
# ``_current_user_config`` 是 ContextVar（**请求级**），即每个 HTTP 请求都会重建整份
# 用户配置：``PlatformUserSettingsService.build_config`` 需要读库、解密，并按 179 个
# 注册字段做覆盖，实测单次约 0.23s（进程冷启动首次约 1.7s），而一次请求会多次调用
# ``get_config()``。FastAPI 单进程下这会长时间占住 GIL，把「首页跳转」拖到数秒。
# 这里再加一层进程级 TTL 缓存；设置变更时用 ``clear_cached_user_config(user_id)`` 立即失效。
_USER_CONFIG_TTL_SECONDS = float(os.getenv("PLATFORM_USER_CONFIG_CACHE_TTL", "60") or 60.0)
_user_config_cache: dict[int, tuple[float, Any]] = {}
_user_config_lock = threading.Lock()


def get_user_data_user_id() -> Optional[int]:
    """Return the platform user bound to the current execution context."""
    return _current_user_id.get()


def set_user_data_user_id(user_id: int) -> Token:
    """Bind a platform user id and return the reset token."""
    normalized = int(user_id)
    if normalized <= 0:
        raise ValueError("user_id must be positive")
    return _current_user_id.set(normalized)


def reset_user_data_user_id(token: Token) -> None:
    """Restore the previous platform user binding."""
    _current_user_id.reset(token)


def get_cached_user_config(user_id: int) -> Optional[Any]:
    """返回该用户的 Config：先查请求级缓存，再查进程级 TTL 缓存。"""
    cached = _current_user_config.get()
    if cached is not None and int(cached[0]) == int(user_id):
        return cached[1]
    if _USER_CONFIG_TTL_SECONDS <= 0:
        return None
    entry = _user_config_cache.get(int(user_id))
    if entry is None:
        return None
    stored_at, config = entry
    if time.time() - stored_at >= _USER_CONFIG_TTL_SECONDS:
        return None
    # 命中进程级缓存后回填请求级缓存，避免同一请求内重复查表
    _current_user_config.set((int(user_id), config))
    return config


def set_cached_user_config(user_id: int, config: Any) -> None:
    """写入请求级 + 进程级（TTL）用户配置缓存。"""
    _current_user_config.set((int(user_id), config))
    with _user_config_lock:
        _user_config_cache[int(user_id)] = (time.time(), config)


def clear_cached_user_config(user_id: Optional[int] = None) -> None:
    """失效用户配置缓存；不传 user_id 时清空全部。"""
    _current_user_config.set(None)
    with _user_config_lock:
        if user_id is None:
            _user_config_cache.clear()
        else:
            _user_config_cache.pop(int(user_id), None)


def get_user_session_prefix(user_id: Optional[int] = None) -> Optional[str]:
    """Return the chat-session namespace for a bound or explicit user."""
    resolved_user_id = get_user_data_user_id() if user_id is None else int(user_id)
    if resolved_user_id is None:
        return None
    return _USER_SESSION_PREFIX.format(user_id=int(resolved_user_id))


def scope_user_session_id(session_id: str) -> str:
    """Namespace a chat session beneath the current platform user."""
    prefix = get_user_session_prefix()
    if prefix is None:
        return session_id
    normalized = str(session_id or "")
    if normalized.startswith(prefix):
        return normalized
    return f"{prefix}{normalized}"


def user_owns_session_id(session_id: str) -> bool:
    """Return whether a chat session belongs to the current platform user."""
    prefix = get_user_session_prefix()
    return prefix is None or str(session_id or "").startswith(prefix)


@contextmanager
def bind_user_data_scope(user_id: int) -> Iterator[None]:
    """Run one block against a specific platform user's private database."""
    token = set_user_data_user_id(user_id)
    try:
        yield
    finally:
        reset_user_data_user_id(token)
