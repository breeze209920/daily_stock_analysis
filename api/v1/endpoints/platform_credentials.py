"""Broker credential vault endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from api.deps import require_platform_user
from api.v1.schemas.platform import (
    BrokerCredentialCreateRequest,
    BrokerCredentialItem,
    BrokerCredentialListResponse,
)
from src.stock_platform.credentials import (
    BrokerCredentialError,
    BrokerCredentialService,
    serialize_credential,
)

router = APIRouter()


def _raise(exc: BrokerCredentialError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"error": exc.code, "message": str(exc)},
    ) from exc


@router.get("", response_model=BrokerCredentialListResponse)
async def list_broker_credentials(
    actor=Depends(require_platform_user),
) -> BrokerCredentialListResponse:
    rows = BrokerCredentialService().list_credentials(user_id=int(actor.id))
    return BrokerCredentialListResponse(
        items=[BrokerCredentialItem(**serialize_credential(row)) for row in rows],
        total=len(rows),
    )


@router.post("", response_model=BrokerCredentialItem)
async def create_broker_credential(
    body: BrokerCredentialCreateRequest,
    actor=Depends(require_platform_user),
) -> BrokerCredentialItem:
    try:
        row = BrokerCredentialService().create_credential(
            user_id=int(actor.id),
            name=body.name,
            broker_id=body.broker_id,
            environment=body.environment,
            config=body.config,
        )
    except (BrokerCredentialError, RuntimeError) as exc:
        if isinstance(exc, BrokerCredentialError):
            _raise(exc)
        raise HTTPException(
            status_code=500,
            detail={"error": "credential_vault_unavailable", "message": str(exc)},
        ) from exc
    return BrokerCredentialItem(**serialize_credential(row))


@router.delete("/{credential_id}", status_code=204)
async def delete_broker_credential(
    credential_id: int,
    actor=Depends(require_platform_user),
) -> None:
    deleted = BrokerCredentialService().delete_credential(
        user_id=int(actor.id),
        credential_id=credential_id,
    )
    if not deleted:
        raise HTTPException(
            status_code=404,
            detail={"error": "credential_not_found", "message": "Credential not found"},
        )

