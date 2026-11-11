# -*- coding: utf-8 -*-
"""
静研堂 —— 在线 Presence & 消息 API
=====================================

路由前缀: /api/v1/sanctum/hub

- POST /heartbeat           心跳（维持在线）
- POST /offline             下线
- GET  /online              谁在线
- POST /contact-preference  设置是否接受沟通
- POST /messages/send       发送私聊消息（自动风控）
- GET  /messages/conversations  我的会话列表
- GET  /messages/session    查看某个会话历史
- POST /messages/read       标记已读
- GET  /messages/unread     未读数

所有接口都需要平台登录。
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from api.deps import require_platform_user
from src.services.sanctum_service import SanctumService
from src.stock_platform.models import PlatformUser

logger = logging.getLogger(__name__)

router = APIRouter()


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

@router.post("/heartbeat", summary="Heartbeat to stay online")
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


@router.post("/offline", summary="Mark self offline")
def offline(user: PlatformUser = Depends(require_platform_user)):
    svc = SanctumService()
    svc.mark_offline(str(user.id))
    return {"success": True}


@router.get("/online", summary="Who is online (presence list)")
def list_online(
    zone: Optional[str] = Query(default=None),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = SanctumService()
    items = svc.list_online_users(zone=zone, exclude_user_id=str(user.id))
    return {"success": True, "data": {"items": items, "total": len(items)}}


@router.post("/contact-preference", summary="Set whether others can contact you")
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

@router.post("/messages/send", summary="Send a private message")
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


@router.get("/messages/conversations", summary="List my conversations")
def list_conversations(user: PlatformUser = Depends(require_platform_user)):
    svc = SanctumService()
    items = svc.list_conversations(str(user.id))
    return {"success": True, "data": {"items": items, "total": len(items)}}


@router.get("/messages/session", summary="List messages of one session")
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


@router.post("/messages/read", summary="Mark session as read")
def mark_session_read(
    payload: MarkReadPayload,
    user: PlatformUser = Depends(require_platform_user),
):
    svc = SanctumService()
    count = svc.mark_session_read(str(user.id), payload.session_id)
    return {"success": True, "data": {"read_count": count}}


@router.get("/messages/unread", summary="Get unread count")
def count_unread(user: PlatformUser = Depends(require_platform_user)):
    svc = SanctumService()
    n = svc.count_unread(str(user.id))
    return {"success": True, "data": {"unread": n}}


@router.post("/messages/session-id", summary="Build session id for two users")
def build_session_id(
    other_user_id: str = Query(..., min_length=1),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = SanctumService()
    sid = svc.build_private_session_id(str(user.id), other_user_id)
    return {"success": True, "data": {"session_id": sid}}
