# -*- coding: utf-8 -*-
"""Notification center API endpoints."""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException
from sqlalchemy import update

from src.storage import AlertNotificationRecord, DatabaseManager

logger = logging.getLogger(__name__)

router = APIRouter()

def _internal_error(message: str, exc: Exception) -> HTTPException:
    logger.error("%s: %s", message, exc, exc_info=True)
    return HTTPException(
        status_code=500,
        detail={"error": "internal_error", "message": f"{message}: {exc!s}"},
    )

@router.post("/notifications/{notification_id}/read", summary="Mark a notification as read")
def mark_read(notification_id: int):
    db = DatabaseManager.get_instance()
    try:
        with db.get_session() as session:
            notif = session.query(AlertNotificationRecord).filter(AlertNotificationRecord.id == notification_id).first()
            if notif:
                notif.success = True # Reusing success field as is_read for web channel
                session.commit()
        return {"success": True}
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        raise _internal_error("Mark read failed", exc)

@router.post("/notifications/read-all", summary="Mark all web notifications as read")
@router.post(
    "/notifications/read_all",
    deprecated=True,
    include_in_schema=True,
    operation_id="mark_all_read_legacy",
    summary="Mark all web notifications as read (deprecated path)",
)
def mark_all_read():
    db = DatabaseManager.get_instance()
    try:
        with db.get_session() as session:
            session.execute(
                update(AlertNotificationRecord)
                .where(AlertNotificationRecord.channel == 'web')
                .where(AlertNotificationRecord.success.is_(False))
                .values(success=True)
            )
            session.commit()
        return {"success": True}
    except Exception as exc:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        raise _internal_error("Mark all read failed", exc)
