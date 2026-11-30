# -*- coding: utf-8 -*-
"""
===================================
界面文案覆盖值 API 路由
===================================

职责：
1. 读取当前文案覆盖值与版本历史
2. 保存 / 重置文案覆盖值并生成版本快照
3. 按版本快照回滚覆盖值
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from api.deps import require_admin
from api.platform_session import resolve_platform_user
from api.v1.schemas.common import ErrorResponse
from api.v1.schemas.ui_text import (
    ResetUITextEntriesRequest,
    SaveUITextEntriesRequest,
    UITextBundleResponse,
    UITextCatalogResponse,
    UITextRestoreResponse,
    UITextVersionDetailResponse,
    UITextVersionListResponse,
    UITextWriteResponse,
)
from src.services.backend_copy import build_backend_copy_catalog
from src.services.ui_text_store import UITextStore, UITextValidationError

logger = logging.getLogger(__name__)

router = APIRouter()


def _get_store() -> UITextStore:
    return UITextStore()


def _resolve_operator(request: Request) -> str:
    """Return an audit label for the current caller."""
    user = resolve_platform_user(request)
    if user is not None:
        value = getattr(user, "username", None) or getattr(user, "display_name", None)
        if value:
            return str(value)
    return "admin"


def _raise_internal_error(action: str, exc: Exception) -> None:
    logger.error("Failed to %s UI text overrides: %s", action, exc, exc_info=True)
    raise HTTPException(
        status_code=500,
        detail={
            "error": "internal_error",
            "message": f"Failed to {action} UI text overrides",
        },
    )


@router.get(
    "/bundle",
    response_model=UITextBundleResponse,
    responses={500: {"description": "Internal server error", "model": ErrorResponse}},
    summary="Get UI text overrides",
    description="Return only overridden UI text values; defaults stay in the web bundle.",
)
def get_ui_text_bundle() -> UITextBundleResponse:
    """Return the current override bundle."""
    try:
        payload = _get_store().get_bundle()
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        _raise_internal_error("load", exc)
    return UITextBundleResponse.model_validate(payload)


@router.get(
    "/catalog",
    response_model=UITextCatalogResponse,
    summary="Get backend copy catalog",
    description="Return backend notification / bot copy keys with defaults and current overrides.",
)
def get_ui_text_catalog() -> UITextCatalogResponse:
    """Return backend copy keys so the settings page can edit them."""
    entries = None
    try:
        bundle = _get_store().get_bundle()
        entries = bundle.get("entries")
    except Exception as exc:
        # 默认文案是静态的：覆盖值读取失败时仍返回目录，避免设置页整页不可用。
        logger.warning("后端文案覆盖值读取失败，catalog 仅返回默认文案: %s", exc, exc_info=True)
    return UITextCatalogResponse.model_validate({"items": build_backend_copy_catalog(entries)})


@router.get(
    "/versions",
    response_model=UITextVersionListResponse,
    responses={500: {"description": "Internal server error", "model": ErrorResponse}},
    summary="List UI text versions",
    description="Return recent version records without snapshot bodies.",
)
def list_ui_text_versions(
    limit: int = Query(50, ge=1, le=200, description="Max version records to return"),
) -> UITextVersionListResponse:
    """Return recent version records."""
    try:
        payload = _get_store().list_versions(limit=limit)
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        _raise_internal_error("list", exc)
    return UITextVersionListResponse.model_validate(payload)


@router.get(
    "/versions/{version_id}",
    response_model=UITextVersionDetailResponse,
    responses={
        404: {"description": "Version not found", "model": ErrorResponse},
        500: {"description": "Internal server error", "model": ErrorResponse},
    },
    summary="Get one UI text version",
    description="Return one version record with its full override snapshot.",
)
def get_ui_text_version(version_id: int) -> UITextVersionDetailResponse:
    """Return one version snapshot."""
    try:
        item = _get_store().get_version(version_id)
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        _raise_internal_error("load", exc)
    if item is None:
        raise HTTPException(
            status_code=404,
            detail={
                "error": "not_found",
                "message": "UI text version not found",
            },
        )
    return UITextVersionDetailResponse.model_validate(item)


@router.post(
    "/entries",
    response_model=UITextWriteResponse,
    dependencies=[Depends(require_admin)],
    responses={
        400: {"description": "Validation failed", "model": ErrorResponse},
        401: {"description": "Unauthorized", "model": ErrorResponse},
        500: {"description": "Internal server error", "model": ErrorResponse},
    },
    summary="Save UI text overrides",
    description="Upsert overrides; an empty text resets that key to its code default.",
)
def save_ui_text_entries(
    request: SaveUITextEntriesRequest,
    http_request: Request,
) -> UITextWriteResponse:
    """Save override values and record a snapshot version."""
    try:
        payload = _get_store().save_entries(
            [item.model_dump() for item in request.items],
            operator=_resolve_operator(http_request),
            summary=request.summary,
        )
    except UITextValidationError as exc:
        raise HTTPException(
            status_code=400,
            detail={"error": "validation_error", "message": str(exc)},
        )
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        _raise_internal_error("save", exc)
    return UITextWriteResponse.model_validate(payload)


@router.post(
    "/reset",
    response_model=UITextWriteResponse,
    dependencies=[Depends(require_admin)],
    responses={
        401: {"description": "Unauthorized", "model": ErrorResponse},
        500: {"description": "Internal server error", "model": ErrorResponse},
    },
    summary="Reset UI text overrides",
    description="Delete overrides for the given keys and fall back to code defaults.",
)
def reset_ui_text_entries(
    request: ResetUITextEntriesRequest,
    http_request: Request,
) -> UITextWriteResponse:
    """Delete overrides and record a snapshot version."""
    try:
        payload = _get_store().reset_entries(
            request.keys,
            operator=_resolve_operator(http_request),
            summary=request.summary,
        )
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        _raise_internal_error("reset", exc)
    return UITextWriteResponse.model_validate(payload)


@router.post(
    "/versions/{version_id}/restore",
    response_model=UITextRestoreResponse,
    dependencies=[Depends(require_admin)],
    responses={
        401: {"description": "Unauthorized", "model": ErrorResponse},
        404: {"description": "Version not found", "model": ErrorResponse},
        500: {"description": "Internal server error", "model": ErrorResponse},
    },
    summary="Restore UI text overrides from a version",
    description="Replace current overrides with the snapshot of the given version.",
)
def restore_ui_text_version(version_id: int, http_request: Request) -> UITextRestoreResponse:
    """Restore a version snapshot and record a new version."""
    try:
        payload = _get_store().restore_version(
            version_id,
            operator=_resolve_operator(http_request),
        )
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        _raise_internal_error("restore", exc)
    if payload is None:
        raise HTTPException(
            status_code=404,
            detail={
                "error": "not_found",
                "message": "UI text version not found",
            },
        )
    return UITextRestoreResponse.model_validate(payload)
