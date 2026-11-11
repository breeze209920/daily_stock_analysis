# -*- coding: utf-8 -*-
"""
静研堂 —— 空间 / 座位 / 预约 API
=====================================

路由前缀: /api/v1/sanctum/seats

- GET  /seats           列出所有区域座位
- POST /reservations    预约座位
- GET  /reservations    我的预约列表
- POST /reservations/{id}/cancel
- POST /reservations/{id}/check-in
- POST /reservations/{id}/check-out

所有接口都需要平台登录（require_platform_user）。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, Field

from api.deps import require_platform_user
from src.services.sanctum_service import SanctumService
from src.stock_platform.models import PlatformUser

logger = logging.getLogger(__name__)

router = APIRouter()

# --------------------------------------------------------------------------- #
# Pydantic schemas                                                             #
# --------------------------------------------------------------------------- #

ZONE_CHOICES = {"zen", "study", "booth", "lounge"}


class SeatItem(BaseModel):
    id: int
    seat_code: str
    zone: str
    capacity: int = 1
    status: str = "active"
    hourly_rate: float = 0.0
    description: Optional[str] = None


class ReservationCreate(BaseModel):
    seat_code: str = Field(..., min_length=1, max_length=32)
    start_time: str = Field(..., description="ISO 8601 起始时间")
    end_time: str = Field(..., description="ISO 8601 结束时间")
    notes: Optional[str] = Field(default=None, max_length=500)


class ReservationItem(BaseModel):
    id: int
    seat_code: str
    user_id: str
    user_name: Optional[str] = None
    start_time: str
    end_time: str
    status: str
    total_amount: Optional[float] = None
    notes: Optional[str] = None


# --------------------------------------------------------------------------- #
# 座位列表                                                                     #
# --------------------------------------------------------------------------- #

@router.get("/seats", summary="List sanctum seats")
def list_seats(
    zone: Optional[str] = Query(default=None, description=f"区域筛选：{sorted(ZONE_CHOICES)}"),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = SanctumService()
    if zone and zone not in ZONE_CHOICES:
        raise HTTPException(status_code=400, detail=f"invalid zone: {zone}")
    items = svc.list_seats(zone=zone)
    return {"success": True, "data": {"items": items, "total": len(items)}}


# --------------------------------------------------------------------------- #
# 预约                                                                         #
# --------------------------------------------------------------------------- #

@router.post("/reservations", summary="Reserve a seat")
def create_reservation(
    req: ReservationCreate,
    user: PlatformUser = Depends(require_platform_user),
):
    svc = SanctumService()
    try:
        start = datetime.fromisoformat(req.start_time)
        end = datetime.fromisoformat(req.end_time)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"时间格式错误: {exc}")
    if end <= start:
        raise HTTPException(status_code=400, detail="结束时间必须晚于开始时间")
    try:
        result = svc.reserve_seat(
            user_id=str(user.id),
            user_name=user.display_name or user.username,
            seat_code=req.seat_code,
            start_time=start,
            end_time=end,
            notes=req.notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"success": True, "data": result}


@router.get("/reservations", summary="List my reservations")
def list_my_reservations(
    status: Optional[str] = Query(default=None, description="reserved / checked_in / completed / cancelled"),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = SanctumService()
    items = svc.list_user_reservations(user_id=str(user.id), status=status)
    return {"success": True, "data": {"items": items, "total": len(items)}}


@router.post("/reservations/{reservation_id}/cancel", summary="Cancel a reservation")
def cancel_reservation(
    reservation_id: int = Path(..., ge=1),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = SanctumService()
    ok = svc.cancel_reservation(reservation_id=reservation_id, user_id=str(user.id))
    if not ok:
        raise HTTPException(status_code=404, detail="预约不存在或无法取消")
    return {"success": True}


@router.post("/reservations/{reservation_id}/check-in", summary="Check in")
def check_in(
    reservation_id: int = Path(..., ge=1),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = SanctumService()
    ok = svc.check_in(reservation_id=reservation_id)
    if not ok:
        raise HTTPException(status_code=404, detail="预约不存在")
    # 同时标记 presence zone
    try:
        svc.heartbeat(
            user_id=str(user.id),
            user_name=user.display_name or user.username,
            zone="sanctum",
            status_message="已签到",
        )
    except Exception:  # noqa: BLE001
        logger.warning("签到 heartbeat 失败", exc_info=True)
    return {"success": True}


@router.post("/reservations/{reservation_id}/check-out", summary="Check out")
def check_out(
    reservation_id: int = Path(..., ge=1),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = SanctumService()
    ok = svc.check_out(reservation_id=reservation_id)
    if not ok:
        raise HTTPException(status_code=404, detail="预约不存在")
    return {"success": True}
