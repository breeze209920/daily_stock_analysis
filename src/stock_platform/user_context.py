"""Request-scoped binding for one platform user's private data store."""

from __future__ import annotations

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
    """Return the cached Config object for one user in this request context."""
    cached = _current_user_config.get()
    if cached is None or int(cached[0]) != int(user_id):
        return None
    return cached[1]


def set_cached_user_config(user_id: int, config: Any) -> None:
    """Cache one user's Config object for the current request context."""
    _current_user_config.set((int(user_id), config))


def clear_cached_user_config() -> None:
    """Invalidate the request-local user Config cache after settings changes."""
    _current_user_config.set(None)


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
