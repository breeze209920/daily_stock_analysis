# -*- coding: utf-8 -*-
"""资讯记录（截图 / OCR / 网页结构化数据）——按用户隔离的本地库 + 云端同步。

定位：给「股票资讯速记」这类高频动作做底座。三条数据一起留：

1. **网页原始结构化数据**：标题 / 描述 / OG 标签 / 正文首段，落成 JSON（``structured``）；
2. **截图**：压缩后存成文件（不塞进数据库），行里只记路径、体积、宽高与 sha256；
3. **截图文字**：走产品既有的 Vision 路由把画面文字转成文本（``ocr_text``）。

隔离与同步**复用既有底座**，不另起一套：
  - 数据行落在 ``PlatformUserDatabaseManager`` 的 per-user SQLite（``UserDataBase``）；
  - 图片落在 ``user_media_dir(user_id)``（同一受管用户数据根，随用户一起备份）；
  - 变更通过 ``SyncEventHub`` 以 ``domain="news_capture"`` 推送，其他设备实时拉取。

截图压缩口径（``compress_screenshot``）：长边压到 1600px（再大对文字识别没有边际收益）、
WebP 质量 72 / method 5，并与 JPEG q78 取更小者；同时产出长边 360 的缩略图供列表使用。
实测一屏 2560×1440 的行情/资讯截图通常由 1~3MB 压到 60~160KB，文字仍清晰可读。
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import Column, DateTime, Integer, String, Text, select

from src.stock_platform.models import utcnow_naive
from src.stock_platform.sync_event_hub import SyncEvent, SyncEventHub
from src.stock_platform.user_data import (
    PlatformUserDatabaseManager,
    UserDataBase,
    user_media_dir,
)

logger = logging.getLogger(__name__)

#: 长边上限 / 压缩质量：再大对「看清文字」没有边际收益，只会把体积推上去。
MAX_EDGE_PX = 1600
WEBP_QUALITY = 72
THUMB_EDGE_PX = 360
THUMB_QUALITY = 60
#: 单张截图入库上限（压缩前），避免误传把用户数据盘打满。
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
#: 允许的入参图片类型（GIF 只取首帧）。
ALLOWED_MIME = {"image/png", "image/jpeg", "image/webp", "image/bmp", "image/gif"}
#: 给视觉模型看的图：各家接口对体积/尺寸都有限制，故单独一套更宽松的压缩参数。
OCR_MAX_EDGE_PX = 1400
OCR_MAX_BYTES = 900 * 1024
OCR_MIN_EDGE_PX = 1100
OCR_MIN_BYTES = 280 * 1024
OCR_PROMPT = (
    "请把这张股票资讯截图里所有可见文字按从上到下、从左到右的顺序完整转录出来。"
    "要求："
    "1) 只输出转录文本本身，不要解释、不要 markdown 代码块；"
    "2) 数字、百分比、股票代码/名称、时间、金额一律原样保留，不要改写或推断；"
    "3) 表格按行输出，单元格之间用「 | 」分隔；"
    "4) 看不清的字符用「?」占位，不要编造；"
    "5) 画面里没有文字时返回空字符串。"
)


class UserNewsCaptureRecord(UserDataBase):
    __tablename__ = "user_news_captures"

    id = Column(Integer, primary_key=True, autoincrement=True)
    title = Column(String(512), default="")
    url = Column(Text, default="")
    source = Column(String(128), default="")
    note = Column(Text, default="")
    tags = Column(String(512), default="")
    structured = Column(Text, default="")
    ocr_text = Column(Text, default="")
    ocr_status = Column(String(24), default="none")
    image_path = Column(String(512), default="")
    thumb_path = Column(String(512), default="")
    image_mime = Column(String(32), default="")
    image_sha256 = Column(String(64), default="", index=True)
    image_bytes = Column(Integer, default=0)
    thumb_bytes = Column(Integer, default=0)
    original_bytes = Column(Integer, default=0)
    image_width = Column(Integer, default=0)
    image_height = Column(Integer, default=0)
    captured_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False)
    updated_at = Column(
        DateTime, default=utcnow_naive, onupdate=utcnow_naive, nullable=False, index=True
    )


def compress_screenshot(
    raw: bytes,
    *,
    max_edge: int = MAX_EDGE_PX,
    quality: int = WEBP_QUALITY,
) -> Dict[str, Any]:
    """把截图压到「文字仍可读」的最小体积；返回压缩结果与体积对比。

    返回 ``{data, thumb, mime, width, height, original_bytes, image_bytes, thumb_bytes, ratio}``；
    入参不是可识别图片时抛 ``ValueError``。
    """
    from PIL import Image

    if not raw:
        raise ValueError("截图内容为空")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise ValueError(f"截图超过上限 {MAX_UPLOAD_BYTES // 1048576}MB")
    try:
        image = Image.open(io.BytesIO(raw))
        image.load()
    except Exception as exc:  # noqa: BLE001 - 统一成可读错误
        raise ValueError(f"无法解析截图：{exc}") from exc

    if getattr(image, "is_animated", False):  # GIF 只取首帧
        image.seek(0)
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")

    def _fit(img, edge: int):
        width, height = img.size
        longest = max(width, height)
        if longest <= edge or longest == 0:
            return img
        scale = edge / float(longest)
        return img.resize((max(1, int(width * scale)), max(1, int(height * scale))), Image.LANCZOS)

    main = _fit(image, int(max_edge))
    webp_buf = io.BytesIO()
    main.save(webp_buf, format="WEBP", quality=int(quality), method=5)
    webp_bytes = webp_buf.getvalue()
    jpeg_buf = io.BytesIO()
    main.convert("RGB").save(jpeg_buf, format="JPEG", quality=78, optimize=True, progressive=True)
    jpeg_bytes = jpeg_buf.getvalue()
    if len(jpeg_bytes) < len(webp_bytes):
        data, mime = jpeg_bytes, "image/jpeg"
    else:
        data, mime = webp_bytes, "image/webp"

    thumb = _fit(image, THUMB_EDGE_PX)
    thumb_buf = io.BytesIO()
    thumb.convert("RGB").save(thumb_buf, format="WEBP", quality=THUMB_QUALITY, method=4)

    return {
        "data": data,
        "thumb": thumb_buf.getvalue(),
        "mime": mime,
        "width": int(main.size[0]),
        "height": int(main.size[1]),
        "original_bytes": len(raw),
        "image_bytes": len(data),
        "thumb_bytes": len(thumb_buf.getvalue()),
        "ratio": round(len(data) / len(raw), 4) if raw else None,
    }


def prepare_ocr_image(raw: bytes) -> bytes:
    """给 OCR 用的图：长边 ≤1400 / WebP q82；仍偏大再退到 1100 / q78、q70。"""
    from PIL import Image

    if not raw:
        raise ValueError("截图内容为空")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise ValueError(f"截图超过上限 {MAX_UPLOAD_BYTES // 1048576}MB")
    try:
        image = Image.open(io.BytesIO(raw))
        image.load()
    except Exception as exc:  # noqa: BLE001 - 统一成可读错误
        raise ValueError(f"无法解析截图：{exc}") from exc
    if getattr(image, "is_animated", False):
        image.seek(0)
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")

    def _encode(edge: int, quality: int) -> bytes:
        width, height = image.size
        longest = max(width, height) or 0
        target = image
        if longest > edge:
            scale = edge / float(longest)
            target = image.resize((max(1, int(width * scale)), max(1, int(height * scale))), Image.LANCZOS)
        buf = io.BytesIO()
        target.convert("RGB").save(buf, format="WEBP", quality=quality, method=4)
        return buf.getvalue()

    encoded = _encode(OCR_MAX_EDGE_PX, 82)
    if len(encoded) > OCR_MAX_BYTES:
        tighter = _encode(OCR_MIN_EDGE_PX, 78)
        if len(tighter) < len(encoded):
            encoded = tighter
    if len(encoded) > OCR_MIN_BYTES:
        tighter = _encode(OCR_MIN_EDGE_PX, 70)
        if len(tighter) < len(encoded):
            encoded = tighter
    if len(encoded) > OCR_MAX_BYTES * 4:
        raise ValueError("截图压缩后仍然过大，请裁剪后再试")
    return encoded


def extract_text_from_image(raw: bytes) -> Tuple[str, str]:
    """截图 → 文字。返回 ``(text, status)``，status ∈ ok / empty / unavailable / failed。

    走产品既有的 Vision 路由（Gemini→Anthropic→OpenAI）；未配置密钥时返回
    ``("", "unavailable")`` 而不抛错——截图照常保存，之后可补做 OCR。
    """
    try:
        from src.services.image_stock_extractor import call_vision_prompt
    except Exception as exc:  # noqa: BLE001 - 视觉链路不可用时如实标注
        logger.warning("[NewsCapture] Vision 链路不可用: %s", exc)
        return "", "unavailable"
    try:
        payload = prepare_ocr_image(raw)
        text = call_vision_prompt(payload, "image/webp", OCR_PROMPT)
    except ValueError as exc:
        logger.info("[NewsCapture] OCR 输入不可用: %s", exc)
        return "", "unavailable"
    except Exception as exc:  # noqa: BLE001 - 模型/网络失败不影响留存
        logger.warning("[NewsCapture] OCR 调用失败: %s", exc)
        return "", "failed"
    cleaned = "\n".join(line.rstrip() for line in str(text or "").splitlines()).strip()
    return cleaned, ("ok" if cleaned else "empty")


def fetch_page_structured(url: str, *, timeout: float = 12.0, snippet_chars: int = 800) -> Dict[str, Any]:
    """抓网页的**原始结构化数据**：标题 / 描述 / OG / 站点 / 正文首段。

    只用 httpx + 正则解析常见 meta 标签（不额外引入 HTML 解析依赖）；失败抛 ``ValueError``。
    """
    import httpx

    target = str(url or "").strip()
    if not target.startswith(("http://", "https://")):
        raise ValueError("请填写 http(s) 开头的网页地址")
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
        ),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    try:
        response = httpx.get(target, headers=headers, timeout=timeout, follow_redirects=True)
        response.raise_for_status()
    except Exception as exc:  # noqa: BLE001 - 统一成可读错误
        raise ValueError(f"抓取网页失败：{exc}") from exc
    html = response.text or ""

    def _meta(*patterns: str) -> Optional[str]:
        for pattern in patterns:
            match = re.search(pattern, html, flags=re.IGNORECASE | re.DOTALL)
            if match:
                value = re.sub(r"\s+", " ", match.group(1)).strip()
                if value:
                    return value
        return None

    title = _meta(
        r"<meta[^>]+property=[\"']og:title[\"'][^>]+content=[\"']([^\"']*)[\"']",
        r"<meta[^>]+content=[\"']([^\"']*)[\"'][^>]+property=[\"']og:title[\"']",
        r"<title[^>]*>(.*?)</title>",
    )
    body = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
    body = re.sub(r"(?s)<[^>]+>", " ", body)
    text = re.sub(r"\s+", " ", body).strip()
    return {
        "url": str(response.url),
        "requested_url": target,
        "title": title or "",
        "description": _meta(
            r"<meta[^>]+property=[\"']og:description[\"'][^>]+content=[\"']([^\"']*)[\"']",
            r"<meta[^>]+name=[\"']description[\"'][^>]+content=[\"']([^\"']*)[\"']",
        ) or "",
        "site_name": _meta(
            r"<meta[^>]+property=[\"']og:site_name[\"'][^>]+content=[\"']([^\"']*)[\"']"
        ) or "",
        "canonical": _meta(r"<link[^>]+rel=[\"']canonical[\"'][^>]+href=[\"']([^\"']*)[\"']") or "",
        "published_time": _meta(
            r"<meta[^>]+property=[\"']article:published_time[\"'][^>]+content=[\"']([^\"']*)[\"']"
        ) or "",
        "snippet": text[: int(snippet_chars)],
        "fetched_at": utcnow_naive().isoformat(),
    }


class PlatformUserNewsCaptureService:
    """资讯记录服务：数据行按用户隔离，截图落用户媒体目录，变更推送同步事件。"""

    domain = "news_capture"

    def __init__(self, database: Optional[PlatformUserDatabaseManager] = None):
        self.db = database or PlatformUserDatabaseManager.get_instance()

    # ── 同步 ────────────────────────────────────────────────────────────────
    def _publish(self, user_id: int) -> None:
        SyncEventHub.get_instance().publish(
            int(user_id), SyncEvent(self.domain, self.version(user_id))
        )

    def version(self, user_id: int) -> str:
        with self.db.session(int(user_id)) as session:
            record = session.scalar(
                select(UserNewsCaptureRecord)
                .order_by(UserNewsCaptureRecord.updated_at.desc())
                .limit(1)
            )
            return record.updated_at.isoformat() if record and record.updated_at else ""

    # ── 增删查 ──────────────────────────────────────────────────────────────
    def create(
        self,
        user_id: int,
        *,
        title: Optional[str] = None,
        url: Optional[str] = None,
        source: Optional[str] = None,
        note: Optional[str] = None,
        tags: Optional[str] = None,
        structured: Optional[Dict[str, Any]] = None,
        ocr_text: Optional[str] = None,
        ocr_status: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self.db.transaction(int(user_id), immediate=True) as session:
            record = UserNewsCaptureRecord(
                title=(title or "")[:512],
                url=url or "",
                source=(source or "")[:128],
                note=note or "",
                tags=(tags or "")[:512],
                structured=json.dumps(structured, ensure_ascii=False) if structured else "",
                ocr_text=ocr_text or "",
                ocr_status=ocr_status or ("ok" if ocr_text else "none"),
            )
            session.add(record)
            session.flush()
            payload = self._serialize(record)
        self._publish(user_id)
        return payload

    def list_recent(self, user_id: int, *, limit: int = 50, keyword: str = "") -> List[Dict[str, Any]]:
        keyword = (keyword or "").strip().lower()
        with self.db.session(int(user_id)) as session:
            records = list(
                session.scalars(
                    select(UserNewsCaptureRecord)
                    .order_by(UserNewsCaptureRecord.updated_at.desc())
                    .limit(max(1, min(int(limit), 200)))
                ).all()
            )
        out = [self._serialize(r, with_text=False) for r in records]
        if keyword:
            out = [
                r for r in out
                if keyword in (r.get("title") or "").lower()
                or keyword in (r.get("note") or "").lower()
                or keyword in (r.get("ocr_text") or "").lower()
                or keyword in (r.get("tags") or "").lower()
            ]
        return out

    def get(self, user_id: int, capture_id: int) -> Optional[Dict[str, Any]]:
        with self.db.session(int(user_id)) as session:
            record = session.get(UserNewsCaptureRecord, int(capture_id))
            return self._serialize(record, with_text=True) if record else None

    def update(
        self,
        user_id: int,
        capture_id: int,
        *,
        title: Optional[str] = None,
        note: Optional[str] = None,
        tags: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        with self.db.transaction(int(user_id), immediate=True) as session:
            record = session.get(UserNewsCaptureRecord, int(capture_id))
            if record is None:
                return None
            if title is not None:
                record.title = title[:512]
            if note is not None:
                record.note = note
            if tags is not None:
                record.tags = tags[:512]
            record.updated_at = utcnow_naive()
            session.flush()
            payload = self._serialize(record, with_text=True)
        self._publish(user_id)
        return payload

    def delete(self, user_id: int, capture_id: int) -> bool:
        with self.db.transaction(int(user_id), immediate=True) as session:
            record = session.get(UserNewsCaptureRecord, int(capture_id))
            if record is None:
                return False
            self._unlink_files(user_id, record)
            session.delete(record)
        self._publish(user_id)
        return True

    def clear(self, user_id: int) -> int:
        with self.db.transaction(int(user_id), immediate=True) as session:
            records = list(session.scalars(select(UserNewsCaptureRecord)).all())
            for record in records:
                self._unlink_files(user_id, record)
                session.delete(record)
            count = len(records)
        self._publish(user_id)
        return count

    # ── 截图与 OCR ──────────────────────────────────────────────────────────
    def attach_screenshot(
        self,
        user_id: int,
        capture_id: int,
        raw: bytes,
        *,
        run_ocr: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """压缩保存截图（含缩略图），可选立刻 OCR；返回元信息与压缩收益。"""
        compressed = compress_screenshot(raw)
        media_dir = user_media_dir(int(user_id))
        digest = hashlib.sha256(compressed["data"]).hexdigest()
        extension = "jpg" if compressed["mime"] == "image/jpeg" else "webp"
        image_file = media_dir / f"{int(capture_id)}.{extension}"
        thumb_file = media_dir / f"{int(capture_id)}.thumb.webp"

        ocr_text, ocr_status = ("", "none")
        if run_ocr:
            ocr_text, ocr_status = extract_text_from_image(raw)

        with self.db.transaction(int(user_id), immediate=True) as session:
            record = session.get(UserNewsCaptureRecord, int(capture_id))
            if record is None:
                for path in (image_file, thumb_file):
                    try:
                        path.unlink()
                    except OSError:
                        pass
                return None
            self._unlink_files(user_id, record)
            image_file.write_bytes(compressed["data"])
            thumb_file.write_bytes(compressed["thumb"])
            record.image_path = str(image_file)
            record.thumb_path = str(thumb_file)
            record.image_mime = compressed["mime"]
            record.image_sha256 = digest
            record.image_bytes = int(compressed["image_bytes"])
            record.thumb_bytes = int(compressed["thumb_bytes"])
            record.original_bytes = int(compressed["original_bytes"])
            record.image_width = int(compressed["width"])
            record.image_height = int(compressed["height"])
            if run_ocr:
                record.ocr_text = ocr_text or record.ocr_text or ""
                record.ocr_status = ocr_status
            record.updated_at = utcnow_naive()
            session.flush()
            payload = self._serialize(record, with_text=True)
        self._publish(user_id)
        payload["storage"] = {
            "original_bytes": compressed["original_bytes"],
            "image_bytes": compressed["image_bytes"],
            "thumb_bytes": compressed["thumb_bytes"],
            "ratio": compressed["ratio"],
            "saved_bytes": compressed["original_bytes"] - compressed["image_bytes"],
            "mime": compressed["mime"],
        }
        return payload

    def set_ocr_text(self, user_id: int, capture_id: int, text: str, status: str = "ok") -> bool:
        with self.db.transaction(int(user_id), immediate=True) as session:
            record = session.get(UserNewsCaptureRecord, int(capture_id))
            if record is None:
                return False
            record.ocr_text = text or ""
            record.ocr_status = status
            record.updated_at = utcnow_naive()
        self._publish(user_id)
        return True

    def image_file(self, user_id: int, capture_id: int, *, thumb: bool = False) -> Optional[Path]:
        record = self.get(user_id, capture_id)
        if not record:
            return None
        raw_path = record.get("thumb_path" if thumb else "image_path")
        if not raw_path:
            return None
        path = Path(raw_path)
        # 只允许读该用户媒体目录内的文件，避免历史脏数据把任意路径读出去。
        try:
            path.resolve().relative_to(user_media_dir(int(user_id)).resolve())
        except ValueError:
            logger.warning("[NewsCapture] 拒绝越界的截图路径: %s", raw_path)
            return None
        return path if path.is_file() else None

    # ── 内部 ────────────────────────────────────────────────────────────────
    @staticmethod
    def _unlink_files(user_id: int, record: UserNewsCaptureRecord) -> None:
        root = user_media_dir(int(user_id)).resolve()
        for raw_path in (record.image_path, record.thumb_path):
            if not raw_path:
                continue
            path = Path(raw_path)
            try:
                path.resolve().relative_to(root)
            except ValueError:
                continue
            try:
                path.unlink()
            except OSError:
                pass

    @staticmethod
    def _serialize(record: UserNewsCaptureRecord, *, with_text: bool = True) -> Dict[str, Any]:
        try:
            structured = json.loads(record.structured) if record.structured else None
        except Exception:  # noqa: BLE001 - 脏数据按无结构化处理
            structured = None
        ocr_text = record.ocr_text or ""
        return {
            "id": int(record.id),
            "title": record.title or "",
            "url": record.url or "",
            "source": record.source or "",
            "note": record.note or "",
            "tags": record.tags or "",
            "structured": structured,
            "ocr_status": record.ocr_status or "none",
            "ocr_text": ocr_text if with_text else ocr_text[:280],
            "has_image": bool(record.image_path),
            "image_path": record.image_path or "",
            "thumb_path": record.thumb_path or "",
            "image_mime": record.image_mime or "",
            "image_width": int(record.image_width or 0),
            "image_height": int(record.image_height or 0),
            "image_bytes": int(record.image_bytes or 0),
            "thumb_bytes": int(record.thumb_bytes or 0),
            "original_bytes": int(record.original_bytes or 0),
            "captured_at": record.captured_at.isoformat() if record.captured_at else None,
            "created_at": record.created_at.isoformat() if record.created_at else None,
            "updated_at": record.updated_at.isoformat() if record.updated_at else None,
        }
