# -*- coding: utf-8 -*-
"""
===================================
LLM Prompt / 报告模板覆盖值 API 路由
===================================
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request

from api.deps import require_admin
from api.platform_session import resolve_platform_user
from api.v1.schemas.common import ErrorResponse
from api.v1.schemas.prompt_template import (
    PromptCatalogItem,
    PromptCatalogResponse,
    PromptPreviewRequest,
    PromptPreviewResponse,
    PromptResetResponse,
    PromptRestoreResponse,
    PromptVersionListResponse,
    PromptWriteResponse,
    SavePromptRequest,
)
from src.services import prompt_registry
from src.services.prompt_registry import PromptValidationError, PromptVersionNotFoundError

logger = logging.getLogger(__name__)

router = APIRouter()


def _resolve_operator(request: Request) -> str:
    """Return an audit label for the current caller."""
    user = resolve_platform_user(request)
    if user is not None:
        value = getattr(user, "username", None) or getattr(user, "display_name", None)
        if value:
            return str(value)
    return "admin"


def _raise_not_found(prompt_id: str) -> None:
    raise HTTPException(
        status_code=404,
        detail={"error": "not_found", "message": f"Prompt not found: {prompt_id}"},
    )


def _raise_internal_error(action: str, exc: Exception) -> None:
    logger.error("Failed to %s prompt overrides: %s", action, exc, exc_info=True)
    raise HTTPException(
        status_code=500,
        detail={"error": "internal_error", "message": f"Failed to {action} prompt overrides"},
    )


@router.get(
    "/catalog",
    response_model=PromptCatalogResponse,
    dependencies=[Depends(require_admin)],
    responses={
        401: {"description": "Unauthorized", "model": ErrorResponse},
        500: {"description": "Internal server error", "model": ErrorResponse},
    },
    summary="Get editable prompt / template catalog",
    description="Return metadata, default content and current overrides for every editable prompt.",
)
def get_prompt_catalog() -> PromptCatalogResponse:
    """Return the prompt catalog."""
    try:
        items = prompt_registry.get_catalog()
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        _raise_internal_error("load", exc)
    return PromptCatalogResponse.model_validate({"items": items})


@router.get(
    "/{prompt_id}",
    response_model=PromptCatalogItem,
    dependencies=[Depends(require_admin)],
    responses={
        401: {"description": "Unauthorized", "model": ErrorResponse},
        404: {"description": "Prompt not found", "model": ErrorResponse},
        500: {"description": "Internal server error", "model": ErrorResponse},
    },
    summary="Get one editable prompt / template",
)
def get_prompt(prompt_id: str) -> PromptCatalogItem:
    """Return one prompt / template entry."""
    try:
        item = prompt_registry.get_prompt(prompt_id)
    except KeyError:
        _raise_not_found(prompt_id)
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        _raise_internal_error("load", exc)
    return PromptCatalogItem.model_validate(item)


@router.put(
    "/{prompt_id}",
    response_model=PromptWriteResponse,
    dependencies=[Depends(require_admin)],
    responses={
        401: {"description": "Unauthorized", "model": ErrorResponse},
        404: {"description": "Prompt not found", "model": ErrorResponse},
        422: {"description": "Validation failed", "model": ErrorResponse},
        500: {"description": "Internal server error", "model": ErrorResponse},
    },
    summary="Save prompt override",
    description="Validate and save an override; an empty content resets the prompt to its default.",
)
def save_prompt(
    prompt_id: str,
    request: SavePromptRequest,
    http_request: Request,
) -> PromptWriteResponse:
    """Save one prompt override and append a version snapshot."""
    try:
        payload = prompt_registry.save_override(
            prompt_id,
            request.content,
            operator=_resolve_operator(http_request),
        )
    except KeyError:
        _raise_not_found(prompt_id)
    except PromptValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "validation_error",
                "message": str(exc),
                "errors": exc.errors,
                "warnings": exc.warnings,
            },
        )
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        _raise_internal_error("save", exc)
    return PromptWriteResponse.model_validate(payload)


@router.post(
    "/{prompt_id}/reset",
    response_model=PromptResetResponse,
    dependencies=[Depends(require_admin)],
    responses={
        401: {"description": "Unauthorized", "model": ErrorResponse},
        404: {"description": "Prompt not found", "model": ErrorResponse},
        500: {"description": "Internal server error", "model": ErrorResponse},
    },
    summary="Reset prompt override",
    description="Delete the override so the code / template-file default applies again.",
)
def reset_prompt(prompt_id: str, http_request: Request) -> PromptResetResponse:
    """Reset one prompt override."""
    try:
        payload = prompt_registry.reset_override(
            prompt_id,
            operator=_resolve_operator(http_request),
        )
    except KeyError:
        _raise_not_found(prompt_id)
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        _raise_internal_error("reset", exc)
    return PromptResetResponse.model_validate(payload)


@router.post(
    "/{prompt_id}/preview",
    response_model=PromptPreviewResponse,
    dependencies=[Depends(require_admin)],
    responses={
        401: {"description": "Unauthorized", "model": ErrorResponse},
        404: {"description": "Prompt not found", "model": ErrorResponse},
        500: {"description": "Internal server error", "model": ErrorResponse},
    },
    summary="Preview prompt content",
    description="Validate a candidate payload and render templates with the built-in sample context.",
)
def preview_prompt(prompt_id: str, request: PromptPreviewRequest) -> PromptPreviewResponse:
    """Validate and preview one candidate payload."""
    try:
        payload = prompt_registry.preview(prompt_id, request.content)
    except KeyError:
        _raise_not_found(prompt_id)
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        _raise_internal_error("preview", exc)
    return PromptPreviewResponse.model_validate(payload)


@router.get(
    "/{prompt_id}/versions",
    response_model=PromptVersionListResponse,
    dependencies=[Depends(require_admin)],
    responses={
        401: {"description": "Unauthorized", "model": ErrorResponse},
        404: {"description": "Prompt not found", "model": ErrorResponse},
        500: {"description": "Internal server error", "model": ErrorResponse},
    },
    summary="List prompt versions",
    description="Return recent snapshots for one prompt (newest first, without bodies).",
)
def list_prompt_versions(prompt_id: str) -> PromptVersionListResponse:
    """Return recent version records for one prompt."""
    try:
        items = prompt_registry.list_versions(prompt_id)
    except KeyError:
        _raise_not_found(prompt_id)
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        _raise_internal_error("list", exc)
    return PromptVersionListResponse.model_validate({"items": items})


@router.post(
    "/{prompt_id}/versions/{version_id}/restore",
    response_model=PromptRestoreResponse,
    dependencies=[Depends(require_admin)],
    responses={
        401: {"description": "Unauthorized", "model": ErrorResponse},
        404: {"description": "Prompt or version not found", "model": ErrorResponse},
        500: {"description": "Internal server error", "model": ErrorResponse},
    },
    summary="Restore prompt from a version",
    description="Apply one snapshot; snapshots equal to the default clear the override.",
)
def restore_prompt_version(prompt_id: str, version_id: int, http_request: Request) -> PromptRestoreResponse:
    """Restore one prompt version."""
    try:
        payload = prompt_registry.restore_version(
            prompt_id,
            version_id,
            operator=_resolve_operator(http_request),
        )
    except KeyError:
        _raise_not_found(prompt_id)
    except PromptVersionNotFoundError:
        raise HTTPException(
            status_code=404,
            detail={"error": "not_found", "message": "Prompt version not found"},
        )
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        _raise_internal_error("restore", exc)
    return PromptRestoreResponse.model_validate(payload)
