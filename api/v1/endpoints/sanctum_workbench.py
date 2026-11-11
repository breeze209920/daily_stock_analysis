# -*- coding: utf-8 -*-
"""
静研堂 —— 投研工作台 API
=====================================

路由前缀: /api/v1/sanctum/workbench

模块：自选股池、持仓、个股笔记、复盘日志。
所有接口都需要平台登录。
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, Field

from api.deps import require_platform_user
from src.services.sanctum_service import SanctumService
from src.stock_platform.models import PlatformUser

logger = logging.getLogger(__name__)

router = APIRouter()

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

@router.get("/workspace/groups", summary="List user's watchlist groups")
def list_workspace_groups(
    user: PlatformUser = Depends(require_platform_user),
):
    svc = svc_factory()
    groups = svc.get_workspace_groups(user_id=str(user.id))
    return {"success": True, "data": {"groups": groups}}


@router.get("/workspace", summary="List workspace items")
def list_workspace(
    group_name: Optional[str] = Query(default=None),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = svc_factory()
    items = svc.get_workspace(user_id=str(user.id), group_name=group_name)
    return {"success": True, "data": {"items": items, "total": len(items)}}


@router.post("/workspace", summary="Add / upsert workspace item")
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


@router.delete("/workspace/{group_name}/{code}", summary="Remove workspace item")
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


@router.post("/workspace/sync-from-system", summary="Sync from system watchlist")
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

@router.get("/holdings", summary="List user holdings (index only)")
def list_holdings(user: PlatformUser = Depends(require_platform_user)):
    svc = svc_factory()
    items = svc.list_holdings(str(user.id))
    return {"success": True, "data": {"items": items, "total": len(items)}}


@router.post("/holdings", summary="Add / upsert a holding reference")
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


@router.delete("/holdings/{code}", summary="Remove a holding reference")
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

@router.get("/notes", summary="List stock notes")
def list_stock_notes(
    code: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = svc_factory()
    items = svc.list_stock_notes(str(user.id), code=code.upper() if code else None, limit=limit)
    return {"success": True, "data": {"items": items, "total": len(items)}}


@router.post("/notes", summary="Create a stock note")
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


@router.patch("/notes/{note_id}", summary="Update a stock note")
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


@router.delete("/notes/{note_id}", summary="Delete a stock note")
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

@router.get("/reviews", summary="List review logs")
def list_review_logs(
    limit: int = Query(default=30, ge=1, le=365),
    user: PlatformUser = Depends(require_platform_user),
):
    svc = svc_factory()
    items = svc.list_review_logs(str(user.id), limit=limit)
    return {"success": True, "data": {"items": items, "total": len(items)}}


@router.get("/reviews/{log_date}", summary="Get one review log by date")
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


@router.post("/reviews", summary="Create / update review log")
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


@router.delete("/reviews/{log_date}", summary="Delete one review log")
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

@router.post("/risk-scan", summary="Client-side preview of risk scan")
def risk_scan(
    body: dict,
    user: PlatformUser = Depends(require_platform_user),
):
    svc = svc_factory()
    text = body.get("text", "")
    result = svc.risk_scan(text)
    return {"success": True, "data": result}
