"""Shared constants for the stock platform domain."""

from __future__ import annotations

SUPPORTED_MARKETS = frozenset({"cn", "hk", "us"})

PLATFORM_ROLES = frozenset({"admin", "manager", "trader", "viewer"})
PLATFORM_USER_STATUSES = frozenset({"active", "disabled", "locked"})

STRATEGY_COMMAND_TYPES = frozenset({"start", "stop", "restart", "reconcile"})
STRATEGY_COMMAND_STATUSES = frozenset(
    {"pending", "processing", "succeeded", "failed", "cancelled"}
)
STRATEGY_RUN_STATUSES = frozenset(
    {"starting", "running", "stopping", "stopped", "failed", "reconciling"}
)

ORDER_STATUSES = frozenset(
    {
        "pending",
        "processing",
        "submitted",
        "partially_filled",
        "filled",
        "failed",
        "cancelled",
        "expired",
    }
)

BROKER_IDS = frozenset({"paper", "alpaca", "ibkr"})

