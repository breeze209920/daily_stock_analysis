"""Multi-user and multi-process stock trading platform domain."""

from __future__ import annotations

from src.stock_platform.constants import (
    PLATFORM_ROLES,
    PLATFORM_USER_STATUSES,
    STRATEGY_COMMAND_TYPES,
    STRATEGY_RUN_STATUSES,
    SUPPORTED_MARKETS,
)

__all__ = [
    "PLATFORM_ROLES",
    "PLATFORM_USER_STATUSES",
    "STRATEGY_COMMAND_TYPES",
    "STRATEGY_RUN_STATUSES",
    "SUPPORTED_MARKETS",
]
