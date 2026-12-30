"""Per-user settings endpoints for the stock platform."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from starlette.concurrency import run_in_threadpool

from api.deps import require_platform_user
from api.v1.schemas.platform import (
    PlatformUserSettingsResponse,
    PlatformUserSettingsUpdateRequest,
)
from src.stock_platform.user_data import PlatformUserDataError
from src.stock_platform.user_settings import (
    PlatformUserSettingsError,
    PlatformUserSettingsService,
)

router = APIRouter()


@router.get("", response_model=PlatformUserSettingsResponse)
async def get_user_settings(
    actor=Depends(require_platform_user),
) -> PlatformUserSettingsResponse:
    """Return only the authenticated user's private settings."""
    try:
        payload = await run_in_threadpool(
            PlatformUserSettingsService().get_settings, int(actor.id)
        )
    except PlatformUserDataError as exc:
        raise HTTPException(status_code=409, detail={"error": "user_data_unavailable", "message": str(exc)}) from exc
    return PlatformUserSettingsResponse.model_validate(payload)


@router.put("", response_model=PlatformUserSettingsResponse)
async def update_user_settings(
    body: PlatformUserSettingsUpdateRequest,
    actor=Depends(require_platform_user),
) -> PlatformUserSettingsResponse:
    """Update only the authenticated user's private settings."""
    try:
        payload = await run_in_threadpool(
            PlatformUserSettingsService().update_settings,
            int(actor.id),
            items=[item.model_dump() for item in body.items],
            expected_version=body.config_version,
        )
    except PlatformUserSettingsError as exc:
        status_code = 409 if "version conflict" in str(exc).lower() else 400
        raise HTTPException(
            status_code=status_code,
            detail={"error": "invalid_user_settings", "message": str(exc)},
        ) from exc
    except PlatformUserDataError as exc:
        raise HTTPException(status_code=409, detail={"error": "user_data_unavailable", "message": str(exc)}) from exc
    return PlatformUserSettingsResponse.model_validate(payload)
