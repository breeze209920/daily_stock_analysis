"""独立记事本 API（/api/v1/notepad）：纯文字笔记，按登录用户隔离。"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from api.deps import require_platform_user
from src.stock_platform.notepad import LIST_LIMIT_MAX, TITLE_MAX, PlatformUserNotepadService

router = APIRouter()


class NoteCreateRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=TITLE_MAX)
    content: Optional[str] = None
    pinned: bool = False


class NoteUpdateRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=TITLE_MAX)
    content: Optional[str] = None
    pinned: Optional[bool] = None


@router.get("", summary="记事本列表（按用户隔离）")
async def list_notes(
    keyword: str = Query("", description="按标题 / 正文过滤"),
    limit: int = Query(LIST_LIMIT_MAX, ge=1, le=LIST_LIMIT_MAX),
    actor=Depends(require_platform_user),
) -> Dict[str, Any]:
    return await run_in_threadpool(_list_notes_sync, keyword, limit, actor)


def _list_notes_sync(keyword: str, limit: int, actor) -> Dict[str, Any]:
    service = PlatformUserNotepadService()
    user_id = int(actor.id)
    return {
        "success": True,
        "items": service.list_all(user_id, keyword=keyword, limit=limit),
        "version": service.version(user_id),
    }


@router.post("", summary="新建一条笔记")
async def create_note(
    body: NoteCreateRequest,
    actor=Depends(require_platform_user),
) -> Dict[str, Any]:
    return await run_in_threadpool(_create_note_sync, body, actor)


def _create_note_sync(body: NoteCreateRequest, actor) -> Dict[str, Any]:
    service = PlatformUserNotepadService()
    item = service.create(
        int(actor.id),
        title=body.title,
        content=body.content,
        pinned=body.pinned,
    )
    return {"success": True, "item": item}


@router.get("/{note_id}", summary="单条笔记")
async def get_note(note_id: int, actor=Depends(require_platform_user)) -> Dict[str, Any]:
    return await run_in_threadpool(_get_note_sync, note_id, actor)


def _get_note_sync(note_id: int, actor) -> Dict[str, Any]:
    service = PlatformUserNotepadService()
    item = service.get(int(actor.id), note_id)
    if item is None:
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    return {"success": True, "item": item}


@router.patch("/{note_id}", summary="修改标题 / 正文 / 置顶")
async def update_note(
    note_id: int,
    body: NoteUpdateRequest,
    actor=Depends(require_platform_user),
) -> Dict[str, Any]:
    return await run_in_threadpool(_update_note_sync, note_id, body, actor)


def _update_note_sync(note_id: int, body: NoteUpdateRequest, actor) -> Dict[str, Any]:
    service = PlatformUserNotepadService()
    item = service.update(
        int(actor.id),
        note_id,
        title=body.title,
        content=body.content,
        pinned=body.pinned,
    )
    if item is None:
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    return {"success": True, "item": item}


@router.delete("/{note_id}", summary="删除单条笔记")
async def delete_note(note_id: int, actor=Depends(require_platform_user)) -> Dict[str, Any]:
    return await run_in_threadpool(_delete_note_sync, note_id, actor)


def _delete_note_sync(note_id: int, actor) -> Dict[str, Any]:
    service = PlatformUserNotepadService()
    return {"success": True, "deleted": service.delete(int(actor.id), note_id)}


@router.delete("", summary="清空当前用户的全部笔记")
async def clear_notes(actor=Depends(require_platform_user)) -> Dict[str, Any]:
    return await run_in_threadpool(_clear_notes_sync, actor)


def _clear_notes_sync(actor) -> Dict[str, Any]:
    service = PlatformUserNotepadService()
    return {"success": True, "deleted": service.clear(int(actor.id))}
