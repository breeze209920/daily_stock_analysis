# -*- coding: utf-8 -*-
"""
静研堂 (Sanctum) 统一接口模块
===================================

原 sanctum_seat / sanctum_workbench / sanctum_hub 三个路由在此合并为一个模块，
对外仍保留 /sanctum/seats、/sanctum/workbench、/sanctum/hub 三组稳定路径。
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, Field

from api.deps import require_platform_user
from src.services.sanctum_service import SanctumService
from src.stock_platform.models import PlatformUser

logger = logging.getLogger(__name__)


seats_router = APIRouter()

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

@seats_router.get("/seats", summary="List sanctum seats")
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

@seats_router.post("/reservations", summary="Reserve a seat")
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


@seats_router.get("/reservations", summary="List my reservations")
def list_my_reservations(
    status: Optional[str] = Query(default=None, description="reserved / checked_in / completed / cancelled"),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = SanctumService()
    items = svc.list_user_reservations(user_id=str(user.id), status=status)
    return {"success": True, "data": {"items": items, "total": len(items)}}


@seats_router.post("/reservations/{reservation_id}/cancel", summary="Cancel a reservation")
def cancel_reservation(
    reservation_id: int = Path(..., ge=1),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = SanctumService()
    ok = svc.cancel_reservation(reservation_id=reservation_id, user_id=str(user.id))
    if not ok:
        raise HTTPException(status_code=404, detail="预约不存在或无法取消")
    return {"success": True}


@seats_router.post("/reservations/{reservation_id}/check-in", summary="Check in")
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


@seats_router.post("/reservations/{reservation_id}/check-out", summary="Check out")
def check_out(
    reservation_id: int = Path(..., ge=1),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = SanctumService()
    ok = svc.check_out(reservation_id=reservation_id)
    if not ok:
        raise HTTPException(status_code=404, detail="预约不存在")
    return {"success": True}


workbench_router = APIRouter()

svc_factory = SanctumService


# --------------------------------------------------------------------------- #
# Schemas                                                                     #
# --------------------------------------------------------------------------- #

class WorkspaceUpsert(BaseModel):
    group_name: str = Field(default="默认池", max_length=64)
    code: str = Field(..., min_length=1, max_length=16)
    name: Optional[str] = Field(default=None, max_length=50)
    market: Optional[str] = Field(default=None, max_length=10)
    tags: Optional[str] = Field(default=None, max_length=255, description="逗号分隔")
    notes: Optional[str] = Field(default=None, max_length=2000)


class HoldingUpsert(BaseModel):
    code: str = Field(..., min_length=1, max_length=16)
    name: Optional[str] = Field(default=None, max_length=50)
    market: Optional[str] = Field(default=None, max_length=10)
    notes: Optional[str] = Field(default=None, max_length=2000)
    tags: Optional[str] = Field(default=None, max_length=255)


class StockNoteCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=16)
    title: str = Field(..., min_length=1, max_length=200)
    content: str = Field(..., min_length=1, max_length=10000)
    name: Optional[str] = Field(default=None, max_length=50)
    category: str = Field(default="研报摘要", max_length=32)
    tags: Optional[str] = Field(default=None, max_length=255)
    image_refs: Optional[str] = Field(default=None)


class StockNotePatch(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    content: Optional[str] = Field(default=None, max_length=10000)
    category: Optional[str] = Field(default=None, max_length=32)
    tags: Optional[str] = Field(default=None, max_length=255)
    image_refs: Optional[str] = Field(default=None)


class ReviewLogUpsert(BaseModel):
    log_date: str = Field(..., description="YYYY-MM-DD；可缺省用今日")
    mood: Optional[str] = Field(default=None, max_length=16)
    market_observation: Optional[str] = Field(default=None)
    trades_summary: Optional[str] = Field(default=None)
    lessons: Optional[str] = Field(default=None)
    gratitude: Optional[str] = Field(default=None)
    stocks_focused: Optional[str] = Field(default=None, description="JSON 数组字符串")


# --------------------------------------------------------------------------- #
# 自选股池                                                                     #
# --------------------------------------------------------------------------- #

@workbench_router.get("/workspace/groups", summary="List user's watchlist groups")
def list_workspace_groups(
    user: PlatformUser = Depends(require_platform_user),
):
    svc = svc_factory()
    groups = svc.get_workspace_groups(user_id=str(user.id))
    return {"success": True, "data": {"groups": groups}}


@workbench_router.get("/workspace", summary="List workspace items")
def list_workspace(
    group_name: Optional[str] = Query(default=None),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = svc_factory()
    items = svc.get_workspace(user_id=str(user.id), group_name=group_name)
    return {"success": True, "data": {"items": items, "total": len(items)}}


@workbench_router.post("/workspace", summary="Add / upsert workspace item")
def upsert_workspace(
    req: WorkspaceUpsert,
    user: PlatformUser = Depends(require_platform_user),
):
    svc = svc_factory()
    item = svc.add_to_workspace(
        user_id=str(user.id),
        group_name=req.group_name,
        code=req.code.upper(),
        name=req.name,
        market=req.market,
        tags=req.tags,
        notes=req.notes,
    )
    return {"success": True, "data": item}


@workbench_router.delete("/workspace/{group_name}/{code}", summary="Remove workspace item")
def remove_workspace(
    group_name: str = Path(..., max_length=64),
    code: str = Path(..., max_length=16),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = svc_factory()
    ok = svc.remove_from_workspace(str(user.id), group_name, code.upper())
    if not ok:
        raise HTTPException(status_code=404, detail="未找到该条目")
    return {"success": True}


@workbench_router.post("/workspace/sync-from-system", summary="Sync from system watchlist")
def sync_from_system_watchlist(
    group_name: str = Query(default="系统自选", max_length=64),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = svc_factory()
    count = svc.sync_from_system_watchlist(str(user.id), group_name=group_name)
    return {"success": True, "data": {"count": count, "group_name": group_name}}


# --------------------------------------------------------------------------- #
# 持仓（用户侧管理）                                                           #
# --------------------------------------------------------------------------- #

@workbench_router.get("/holdings", summary="List user holdings (index only)")
def list_holdings(user: PlatformUser = Depends(require_platform_user)):
    svc = svc_factory()
    items = svc.list_holdings(str(user.id))
    return {"success": True, "data": {"items": items, "total": len(items)}}


@workbench_router.post("/holdings", summary="Add / upsert a holding reference")
def upsert_holding(
    req: HoldingUpsert,
    user: PlatformUser = Depends(require_platform_user),
):
    svc = svc_factory()
    item = svc.upsert_holding(
        user_id=str(user.id),
        code=req.code.upper(),
        name=req.name,
        market=req.market,
        notes=req.notes,
        tags=req.tags,
    )
    return {"success": True, "data": item}


@workbench_router.delete("/holdings/{code}", summary="Remove a holding reference")
def remove_holding(
    code: str = Path(..., max_length=16),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = svc_factory()
    ok = svc.remove_holding(str(user.id), code.upper())
    if not ok:
        raise HTTPException(status_code=404, detail="未找到该持仓条目")
    return {"success": True}


# --------------------------------------------------------------------------- #
# 个股研报笔记                                                                 #
# --------------------------------------------------------------------------- #

@workbench_router.get("/notes", summary="List stock notes")
def list_stock_notes(
    code: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = svc_factory()
    items = svc.list_stock_notes(str(user.id), code=code.upper() if code else None, limit=limit)
    return {"success": True, "data": {"items": items, "total": len(items)}}


@workbench_router.post("/notes", summary="Create a stock note")
def create_stock_note(
    req: StockNoteCreate,
    user: PlatformUser = Depends(require_platform_user),
):
    svc = svc_factory()
    item = svc.create_stock_note(
        user_id=str(user.id),
        code=req.code.upper(),
        name=req.name,
        title=req.title,
        category=req.category,
        content=req.content,
        tags=req.tags,
        image_refs=req.image_refs,
    )
    return {"success": True, "data": item}


@workbench_router.patch("/notes/{note_id}", summary="Update a stock note")
def update_stock_note(
    note_id: int = Path(..., ge=1),
    req: StockNotePatch = ...,
    user: PlatformUser = Depends(require_platform_user),
):
    svc = svc_factory()
    existing = svc.get_stock_note(note_id)
    if not existing or existing.get("user_id") != str(user.id):
        raise HTTPException(status_code=404, detail="笔记不存在")
    item = svc.update_stock_note(
        note_id,
        title=req.title,
        content=req.content,
        category=req.category,
        tags=req.tags,
        image_refs=req.image_refs,
    )
    return {"success": True, "data": item}


@workbench_router.delete("/notes/{note_id}", summary="Delete a stock note")
def delete_stock_note(
    note_id: int = Path(..., ge=1),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = svc_factory()
    existing = svc.get_stock_note(note_id)
    if not existing or existing.get("user_id") != str(user.id):
        raise HTTPException(status_code=404, detail="笔记不存在")
    svc.delete_stock_note(note_id)
    return {"success": True}


# --------------------------------------------------------------------------- #
# 复盘日志                                                                     #
# --------------------------------------------------------------------------- #

@workbench_router.get("/reviews", summary="List review logs")
def list_review_logs(
    limit: int = Query(default=30, ge=1, le=365),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = svc_factory()
    items = svc.list_review_logs(str(user.id), limit=limit)
    return {"success": True, "data": {"items": items, "total": len(items)}}


@workbench_router.get("/reviews/{log_date}", summary="Get one review log by date")
def get_review_log(
    log_date: str = Path(...),
    user: PlatformUser = Depends(require_platform_user),
):
    try:
        d = date.fromisoformat(log_date)
    except ValueError:
        raise HTTPException(status_code=400, detail="日期格式错误，应为 YYYY-MM-DD")
    svc = svc_factory()
    item = svc.get_review_log(str(user.id), d)
    if not item:
        raise HTTPException(status_code=404, detail="当日复盘不存在")
    return {"success": True, "data": item}


@workbench_router.post("/reviews", summary="Create / update review log")
def save_review_log(
    req: ReviewLogUpsert,
    user: PlatformUser = Depends(require_platform_user),
):
    try:
        d = date.fromisoformat(req.log_date)
    except ValueError:
        raise HTTPException(status_code=400, detail="日期格式错误，应为 YYYY-MM-DD")
    svc = svc_factory()
    item = svc.save_review_log(
        user_id=str(user.id),
        log_date=d,
        mood=req.mood,
        market_observation=req.market_observation,
        trades_summary=req.trades_summary,
        lessons=req.lessons,
        gratitude=req.gratitude,
        stocks_focused=req.stocks_focused,
    )
    return {"success": True, "data": item}


@workbench_router.delete("/reviews/{log_date}", summary="Delete one review log")
def delete_review_log(
    log_date: str = Path(...),
    user: PlatformUser = Depends(require_platform_user),
):
    try:
        d = date.fromisoformat(log_date)
    except ValueError:
        raise HTTPException(status_code=400, detail="日期格式错误")
    svc = svc_factory()
    ok = svc.delete_review_log(str(user.id), d)
    if not ok:
        raise HTTPException(status_code=404, detail="当日复盘不存在")
    return {"success": True}


# --------------------------------------------------------------------------- #
# 风控扫描（客户端可选）                                                        #
# --------------------------------------------------------------------------- #

@workbench_router.post("/risk-scan", summary="Client-side preview of risk scan")
def risk_scan(
    body: dict,
    user: PlatformUser = Depends(require_platform_user),
):
    svc = svc_factory()
    text = body.get("text", "")
    result = svc.risk_scan(text)
    return {"success": True, "data": result}



hub_router = APIRouter()

# --------------------------------------------------------------------------- #
# Schemas                                                                     #
# --------------------------------------------------------------------------- #

class HeartbeatPayload(BaseModel):
    zone: Optional[str] = Field(default=None, description="zen / study / booth / sanctum / online")
    status_message: Optional[str] = Field(default=None, max_length=255)
    avatar: Optional[str] = Field(default=None, max_length=255)
    allow_contact: Optional[bool] = Field(default=None, description="None 表示不变")


class ContactPreferencePayload(BaseModel):
    allow_contact: bool


class SendMessagePayload(BaseModel):
    receiver_id: str = Field(..., min_length=1, max_length=64, description="对方 user_id")
    content: str = Field(..., min_length=1, max_length=2000)
    seat_booth_code: Optional[str] = Field(default=None, max_length=32)


class MarkReadPayload(BaseModel):
    session_id: str


# --------------------------------------------------------------------------- #
# Presence                                                                    #
# --------------------------------------------------------------------------- #

@hub_router.post("/heartbeat", summary="Heartbeat to stay online")
def heartbeat(
    payload: HeartbeatPayload,
    user: PlatformUser = Depends(require_platform_user),
):
    svc = SanctumService()
    svc.heartbeat(
        user_id=str(user.id),
        user_name=user.display_name or user.username,
        zone=payload.zone,
        status_message=payload.status_message,
        avatar=payload.avatar,
        allow_contact=payload.allow_contact,
    )
    return {"success": True}


@hub_router.post("/offline", summary="Mark self offline")
def offline(user: PlatformUser = Depends(require_platform_user)):
    svc = SanctumService()
    svc.mark_offline(str(user.id))
    return {"success": True}


@hub_router.get("/online", summary="Who is online (presence list)")
def list_online(
    zone: Optional[str] = Query(default=None),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = SanctumService()
    items = svc.list_online_users(zone=zone, exclude_user_id=str(user.id))
    return {"success": True, "data": {"items": items, "total": len(items)}}


@hub_router.post("/contact-preference", summary="Set whether others can contact you")
def set_contact_preference(
    payload: ContactPreferencePayload,
    user: PlatformUser = Depends(require_platform_user),
):
    svc = SanctumService()
    svc.set_allow_contact(str(user.id), payload.allow_contact)
    return {"success": True, "data": {"allow_contact": payload.allow_contact}}


# --------------------------------------------------------------------------- #
# 消息                                                                        #
# --------------------------------------------------------------------------- #

@hub_router.post("/messages/send", summary="Send a private message")
def send_message(
    payload: SendMessagePayload,
    user: PlatformUser = Depends(require_platform_user),
):
    svc = SanctumService()
    try:
        msg = svc.send_private_message(
            sender_id=str(user.id),
            sender_name=user.display_name or user.username,
            receiver_id=payload.receiver_id,
            content=payload.content,
            seat_booth_code=payload.seat_booth_code,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    return {"success": True, "data": msg}


@hub_router.get("/messages/conversations", summary="List my conversations")
def list_conversations(user: PlatformUser = Depends(require_platform_user)):
    svc = SanctumService()
    items = svc.list_conversations(str(user.id))
    return {"success": True, "data": {"items": items, "total": len(items)}}


@hub_router.get("/messages/session", summary="List messages of one session")
def list_session_messages(
    session_id: str = Query(..., min_length=1),
    limit: int = Query(default=200, ge=1, le=1000),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = SanctumService()
    # 权限：只允许查自己参与的 session
    if session_id.startswith("priv:"):
        parts = session_id.split(":")
        if str(user.id) not in parts:
            raise HTTPException(status_code=403, detail="无权访问该会话")
    items = svc.list_session_messages(session_id=session_id, limit=limit)
    return {"success": True, "data": {"items": items, "total": len(items)}}


@hub_router.post("/messages/read", summary="Mark session as read")
def mark_session_read(
    payload: MarkReadPayload,
    user: PlatformUser = Depends(require_platform_user),
):
    svc = SanctumService()
    count = svc.mark_session_read(str(user.id), payload.session_id)
    return {"success": True, "data": {"read_count": count}}


@hub_router.get("/messages/unread", summary="Get unread count")
def count_unread(user: PlatformUser = Depends(require_platform_user)):
    svc = SanctumService()
    n = svc.count_unread(str(user.id))
    return {"success": True, "data": {"unread": n}}


@hub_router.post("/messages/session-id", summary="Build session id for two users")
def build_session_id(
    other_user_id: str = Query(..., min_length=1),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = SanctumService()
    sid = svc.build_private_session_id(str(user.id), other_user_id)
    return {"success": True, "data": {"session_id": sid}}


router = APIRouter()
router.include_router(seats_router, prefix="/seats", tags=["Sanctum · 空间预约"])
router.include_router(workbench_router, prefix="/workbench", tags=["Sanctum · 投研工作台"])
router.include_router(hub_router, prefix="/hub", tags=["Sanctum · 在线交流"])
