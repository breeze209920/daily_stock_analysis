# -*- coding: utf-8 -*-
"""New stock identification & alert API endpoints."""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from api.v1.schemas.common import ErrorResponse
from api.v1.schemas.new_stocks import (
    NewStockDetailResponse,
    NewStockListData,
    NewStockListResponse,
    NewStockRefreshData,
    NewStockRefreshRequest,
    NewStockRefreshResponse,
    NewStockReviewRequest,
    NewStockReviewResponse,
    NewStockStatsData,
    NewStockStatsResponse,
    NewStockTodayAlertsData,
    NewStockTodayAlertsResponse,
)
from src.services.new_stock_service import (
    NewStockNotFoundError,
    NewStockService,
    NewStockValidationError,
)

logger = logging.getLogger(__name__)

router = APIRouter()


def _bad_request(exc: Exception, *, error: str = "validation_error") -> HTTPException:
    return HTTPException(status_code=400, detail={"error": error, "message": str(exc)})


def _not_found(exc: Exception) -> HTTPException:
    return HTTPException(status_code=404, detail={"error": "not_found", "message": str(exc)})


def _internal_error(message: str, exc: Exception) -> HTTPException:
    logger.error("%s: %s", message, exc, exc_info=True)
    return HTTPException(
        status_code=500,
        detail={"error": "internal_error", "message": f"{message}: {str(exc)}"},
    )


_VALID_STATUS = ("all", "in_window", "regular", "review")


@router.get(
    "/list",
    response_model=NewStockListResponse,
    responses={400: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
    summary="List new stock registry items",
)
def list_new_stocks(
    status: str = Query("all", description="all | in_window | regular | review"),
    limit: int = Query(100, ge=1, le=500),
) -> NewStockListResponse:
    service = NewStockService()
    try:
        if status not in _VALID_STATUS:
            raise NewStockValidationError(
                f"status 必须为 {'/'.join(_VALID_STATUS)}"
            )
        data = service.list_items(status=status, limit=limit)
        return NewStockListResponse(data=NewStockListData(**data))
    except NewStockValidationError as exc:
        raise _bad_request(exc)
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        raise _internal_error("List new stocks failed", exc)


@router.get(
    "/alerts/today",
    response_model=NewStockTodayAlertsResponse,
    responses={500: {"model": ErrorResponse}},
    summary="Get today's new stock window notices",
)
def get_today_alerts() -> NewStockTodayAlertsResponse:
    service = NewStockService()
    try:
        data = service.detect_today_notices()
        return NewStockTodayAlertsResponse(data=NewStockTodayAlertsData(**data))
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        raise _internal_error("Get new stock notices failed", exc)


@router.get(
    "/stats",
    response_model=NewStockStatsResponse,
    responses={500: {"model": ErrorResponse}},
    summary="Get new stock identification statistics",
)
def get_stats() -> NewStockStatsResponse:
    service = NewStockService()
    try:
        return NewStockStatsResponse(data=NewStockStatsData(**service.stats()))
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        raise _internal_error("Get new stock stats failed", exc)


@router.post(
    "/refresh",
    response_model=NewStockRefreshResponse,
    responses={400: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
    summary="Refresh new stock registry from data sources",
)
def refresh_new_stocks(request: Optional[NewStockRefreshRequest] = None) -> NewStockRefreshResponse:
    service = NewStockService()
    try:
        lookback = request.lookbackDays if request is not None else None
        if lookback is not None and lookback <= 0:
            raise NewStockValidationError("lookbackDays 必须为正整数")
        return NewStockRefreshResponse(data=NewStockRefreshData(**service.refresh(lookback)))
    except NewStockValidationError as exc:
        raise _bad_request(exc)
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        raise _internal_error("Refresh new stocks failed", exc)


@router.get(
    "/{code}",
    response_model=NewStockDetailResponse,
    responses={404: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
    summary="Get one new stock registry item",
)
def get_new_stock(code: str) -> NewStockDetailResponse:
    service = NewStockService()
    try:
        return NewStockDetailResponse(data=service.get_item(code))
    except NewStockNotFoundError as exc:
        raise _not_found(exc)
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        raise _internal_error("Get new stock failed", exc)


@router.post(
    "/{code}/review",
    response_model=NewStockReviewResponse,
    responses={
        400: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
    summary="Review a new stock listing date",
)
def review_new_stock(code: str, request: NewStockReviewRequest) -> NewStockReviewResponse:
    service = NewStockService()
    try:
        item = service.review(
            code,
            request.decision,
            listing_date=request.listingDate,
            note=request.note,
        )
        return NewStockReviewResponse(data=item)
    except NewStockNotFoundError as exc:
        raise _not_found(exc)
    except NewStockValidationError as exc:
        raise _bad_request(exc)
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        raise _internal_error("Review new stock failed", exc)
