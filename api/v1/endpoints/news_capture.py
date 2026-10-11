"""股票资讯速记：截图 / OCR / 网页结构化数据（按登录用户隔离，随账号跨设备同步）。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field

from api.deps import require_platform_user
from src.stock_platform.news_capture import (
    ALLOWED_MIME,
    MAX_UPLOAD_BYTES,
    PlatformUserNewsCaptureService,
    fetch_page_structured,
    extract_text_from_image,
)

router = APIRouter()


class CaptureCreateRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=512)
    url: Optional[str] = None
    source: Optional[str] = Field(default=None, max_length=128)
    note: Optional[str] = None
    tags: Optional[str] = Field(default=None, max_length=512)
    structured: Optional[Dict[str, Any]] = None


class CaptureUpdateRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=512)
    note: Optional[str] = None
    tags: Optional[str] = Field(default=None, max_length=512)


class CaptureFetchRequest(BaseModel):
    url: str = Field(..., min_length=4)


@router.get("", summary="资讯记录列表（按用户隔离）")
async def list_captures(
    limit: int = Query(50, ge=1, le=200),
    keyword: str = Query("", description="按标题/备注/OCR 文本/标签过滤"),
    actor=Depends(require_platform_user),
) -> Dict[str, Any]:
    service = PlatformUserNewsCaptureService()
    user_id = int(actor.id)
    return {
        "success": True,
        "items": service.list_recent(user_id, limit=limit, keyword=keyword),
        "version": service.version(user_id),
    }


@router.post("", summary="新建一条资讯记录")
async def create_capture(
    body: CaptureCreateRequest,
    actor=Depends(require_platform_user),
) -> Dict[str, Any]:
    service = PlatformUserNewsCaptureService()
    item = service.create(
        int(actor.id),
        title=body.title,
        url=body.url,
        source=body.source,
        note=body.note,
        tags=body.tags,
        structured=body.structured,
    )
    return {"success": True, "item": item}


@router.post("/fetch", summary="抓取网页原始结构化数据（不落库）")
def fetch_capture(
    body: CaptureFetchRequest,
    actor=Depends(require_platform_user),
) -> Dict[str, Any]:
    # 同步 def：抓网页是阻塞 IO，交给 FastAPI 线程池，别挡住事件循环。
    try:
        structured = fetch_page_structured(body.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error": "fetch_failed", "message": str(exc)}) from exc
    return {"success": True, "structured": structured}


@router.get("/{capture_id}", summary="单条资讯记录")
async def get_capture(capture_id: int, actor=Depends(require_platform_user)) -> Dict[str, Any]:
    service = PlatformUserNewsCaptureService()
    item = service.get(int(actor.id), capture_id)
    if item is None:
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    return {"success": True, "item": item}


@router.patch("/{capture_id}", summary="修改标题 / 备注 / 标签")
async def update_capture(
    capture_id: int,
    body: CaptureUpdateRequest,
    actor=Depends(require_platform_user),
) -> Dict[str, Any]:
    service = PlatformUserNewsCaptureService()
    item = service.update(
        int(actor.id), capture_id, title=body.title, note=body.note, tags=body.tags
    )
    if item is None:
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    return {"success": True, "item": item}


@router.delete("/{capture_id}", summary="删除单条记录（含截图）")
async def delete_capture(capture_id: int, actor=Depends(require_platform_user)) -> Dict[str, Any]:
    service = PlatformUserNewsCaptureService()
    return {"success": True, "deleted": service.delete(int(actor.id), capture_id)}


@router.delete("", summary="清空当前用户的资讯记录")
async def clear_captures(actor=Depends(require_platform_user)) -> Dict[str, Any]:
    service = PlatformUserNewsCaptureService()
    return {"success": True, "deleted": service.clear(int(actor.id))}


@router.post("/{capture_id}/screenshot", summary="上传截图：压缩入库 + 提取文字")
def upload_screenshot(
    capture_id: int,
    file: UploadFile = File(..., description="截图文件（png/jpeg/webp/bmp/gif）"),
    run_ocr: bool = Query(True, description="是否立刻调用 Vision 提取文字"),
    actor=Depends(require_platform_user),
) -> Dict[str, Any]:
    # 同步 def：PIL 压缩与视觉模型调用都是阻塞的，交给线程池。
    raw = file.file.read()
    if not raw:
        raise HTTPException(status_code=400, detail={"error": "empty_file"})
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail={"error": "too_large", "message": f"截图超过 {MAX_UPLOAD_BYTES // 1048576}MB"},
        )
    if (file.content_type or "") and file.content_type not in ALLOWED_MIME:
        raise HTTPException(
            status_code=415,
            detail={"error": "unsupported_type", "message": f"不支持的图片类型：{file.content_type}"},
        )
    service = PlatformUserNewsCaptureService()
    try:
        item = service.attach_screenshot(int(actor.id), capture_id, raw, run_ocr=run_ocr)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error": "invalid_image", "message": str(exc)}) from exc
    if item is None:
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    return {"success": True, "item": item}


@router.post("/{capture_id}/ocr", summary="用已保存的截图重跑文字提取")
def rerun_ocr(capture_id: int, actor=Depends(require_platform_user)) -> Dict[str, Any]:
    service = PlatformUserNewsCaptureService()
    user_id = int(actor.id)
    path = service.image_file(user_id, capture_id)
    if path is None:
        raise HTTPException(status_code=404, detail={"error": "no_screenshot"})
    text, status, engine = extract_text_from_image(path.read_bytes())
    if status in {"unavailable", "failed"}:
        # 不覆盖已有文本，只如实回报状态，让前端提示"稍后重试/需配置视觉模型"。
        return {"success": False, "ocr_status": status, "message": "文字提取不可用"}
    service.set_ocr_text(user_id, capture_id, text, status, engine)
    return {"success": True, "ocr_status": status, "ocr_engine": engine, "ocr_text": text}


@router.post("/{capture_id}/stocks/extract", summary="从已保存的文字里重新识别关联个股")
async def extract_capture_stocks(
    capture_id: int,
    actor=Depends(require_platform_user),
) -> Dict[str, Any]:
    service = PlatformUserNewsCaptureService()
    stocks = service.extract_stocks(int(actor.id), capture_id)
    if stocks is None:
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    return {"success": True, "stocks": stocks}


@router.get("/{capture_id}/image", summary="读取截图（压缩版）")
def get_capture_image(
    capture_id: int,
    thumb: bool = Query(False, description="true 时返回列表用缩略图"),
    actor=Depends(require_platform_user),
) -> Response:
    service = PlatformUserNewsCaptureService()
    path = service.image_file(int(actor.id), capture_id, thumb=thumb)
    if path is None:
        raise HTTPException(status_code=404, detail={"error": "no_screenshot"})
    media_type = "image/webp" if path.suffix.lower() == ".webp" else "image/jpeg"
    return Response(
        content=path.read_bytes(),
        media_type=media_type,
        headers={"Cache-Control": "private, max-age=3600"},
    )
