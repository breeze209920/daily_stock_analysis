"""Broker account synchronization and reconciliation endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from api.deps import require_platform_user
from src.stock_platform.broker_accounts import (
    BrokerAccountPlatformError,
    BrokerAccountService,
    serialize_account_snapshot,
)

router = APIRouter()


def _raise(exc: BrokerAccountPlatformError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"error": exc.code, "message": str(exc)},
    ) from exc


@router.post("/{credential_id}/sync")
async def sync_broker_account(
    credential_id: int,
    actor=Depends(require_platform_user),
):
    try:
        return BrokerAccountService().sync_account(
            user_id=int(actor.id),
            credential_id=credential_id,
        )
    except BrokerAccountPlatformError as exc:
        _raise(exc)


@router.get("/{credential_id}/snapshot")
async def get_broker_snapshot(
    credential_id: int,
    actor=Depends(require_platform_user),
):
    row = BrokerAccountService().latest_snapshot(
        user_id=int(actor.id),
        credential_id=credential_id,
    )
    return serialize_account_snapshot(row) if row else None


@router.get("/{credential_id}/positions")
async def list_broker_positions(
    credential_id: int,
    actor=Depends(require_platform_user),
):
    from src.stock_platform.broker_accounts import serialize_account_position

    rows = BrokerAccountService().list_positions(
        user_id=int(actor.id),
        credential_id=credential_id,
    )
    return {
        "items": [serialize_account_position(row) for row in rows],
        "total": len(rows),
    }


@router.get("/{credential_id}/reconciliation")
async def reconcile_broker_positions(
    credential_id: int,
    actor=Depends(require_platform_user),
):
    return BrokerAccountService().reconcile_strategy_positions(
        user_id=int(actor.id),
        credential_id=credential_id,
    )

