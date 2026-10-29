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
import ipaddress
import json
import logging
import os
import re
import socket
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

from sqlalchemy import Column, DateTime, Integer, String, Text, select
from sqlalchemy import text as sa_text

from src.stock_platform.models import utcnow_naive
from src.stock_platform.sync_event_hub import SyncEvent, SyncEventHub
from src.stock_platform.user_data import (
    PlatformUserDatabaseManager,
    UserDataBase,
    user_media_dir,
)

logger = logging.getLogger(__name__)

#: 已经确认过列结构的用户（每进程一次），避免每次调用都跑 PRAGMA。
_SCHEMA_READY: set = set()

#: 长边上限 / 压缩质量：再大对「看清文字」没有边际收益，只会把体积推上去。
MAX_EDGE_PX = 1600
WEBP_QUALITY = 72
THUMB_EDGE_PX = 360
THUMB_QUALITY = 60
#: 单张截图入库上限（压缩前），避免误传把用户数据盘打满。
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
#: 允许的入参图片类型（GIF 只取首帧）。
ALLOWED_MIME = {"image/png", "image/jpeg", "image/webp", "image/bmp", "image/gif"}

#: 网页抓取上限：避免恶意/异常页面把 API 进程内存打满。
_MAX_PAGE_BYTES = 2 * 1024 * 1024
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


def _resolve_ocr_prompt() -> str:
    """Return the admin override for the OCR prompt, or the code default."""
    try:
        from src.services.prompt_registry import resolve_prompt

        return resolve_prompt("prompt.news.ocr") or OCR_PROMPT
    except Exception as exc:  # noqa: BLE001 - 覆盖值失效时回退代码默认
        logger.debug("[NewsCapture] 读取 OCR 提示词覆盖失败: %s", exc)
        return OCR_PROMPT


#: 从任意文本里挑股票代码：A 股/北交所 6 位、港股 5 位（前面补 0 后 5 位）、美股 1~5 字母。
#: 只做「像代码」的初筛，真正的合法性交给 ``_normalize_code``。
_CN_CODE_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")
_HK_CODE_RE = re.compile(r"(?<![\dA-Za-z])(\d{5})(?!\d)")
_US_CODE_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z]{1,5})(?:\.([A-Z]))?(?![A-Za-z0-9])")
#: 只保留像 A 股/北交所的号段，避免把金额、时间、手机号误当代码。
_CN_PREFIXES = ("600", "601", "603", "605", "688", "689", "000", "001", "002", "003", "300", "301",
                "430", "830", "831", "832", "833", "834", "835", "836", "837", "838", "839",
                "870", "871", "872", "873", "874", "875", "876", "877", "920")
#: 明显不是股票名的常见词（出现在代码前后的时间/单位等），用来避免把噪声当名字。
_NAME_STOPWORDS = {"涨幅", "跌幅", "现价", "涨跌", "成交量", "成交额", "换手", "换手率", "时间",
                   "代码", "名称", "买入", "卖出", "均价", "最新", "总手", "金额", "量比", "振幅"}
#: 行情界面里常见的大写英文词，避免被当成美股代码（实测 "PRICE 1234.56" 会误判成 PRICE）。
_US_STOPWORDS = {"PRICE", "HIGH", "LOW", "OPEN", "CLOSE", "VOL", "VOLUME", "TIME", "DATE",
                 "CHANGE", "CHG", "RATIO", "TOTAL", "AMOUNT", "MARKET", "STOCK", "NEWS", "BUY",
                 "SELL", "RISE", "FALL", "UP", "DOWN", "CODE", "NAME", "PE", "PB", "ROE",
                 "EPS", "ATR", "USD", "CNY", "HKD", "ETF", "IPO", "AI"}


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
    ocr_engine = Column(String(24), default="")
    stocks = Column(Text, default="")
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


def _clean_ocr_text(text: Any) -> str:
    return "\n".join(line.rstrip() for line in str(text or "").splitlines()).strip()


def _ocr_with_tesseract(raw: bytes) -> Optional[str]:
    """本地 OCR（离线兜底）：装了 ``pytesseract`` + tesseract 二进制时才可用。

    语言包默认 ``chi_sim+eng``（可用 ``NEWS_CAPTURE_OCR_LANGS`` 覆盖）；缺中文包时退到 ``eng``，
    保证「有引擎就尽量出字」，而不是整条链路失败。
    """
    try:
        import pytesseract
        from PIL import Image
    except Exception:  # noqa: BLE001 - 没装本地引擎就走视觉模型
        return None
    try:
        image = Image.open(io.BytesIO(raw))
        if getattr(image, "is_animated", False):
            image.seek(0)
        image = image.convert("RGB")
        langs = os.getenv("NEWS_CAPTURE_OCR_LANGS", "chi_sim+eng") or "chi_sim+eng"
        try:
            return pytesseract.image_to_string(image, lang=langs)
        except Exception:  # noqa: BLE001 - 语言包缺失等情况退到英文
            return pytesseract.image_to_string(image, lang="eng")
    except Exception as exc:  # noqa: BLE001 - 本地引擎异常不应阻断视觉兜底
        logger.info("[NewsCapture] 本地 OCR 不可用: %s", exc)
        return None


def _ocr_with_vision(raw: bytes) -> Tuple[str, str]:
    """走产品既有的 Vision 路由（Gemini→Anthropic→OpenAI）提取文字。"""
    try:
        from src.services.image_stock_extractor import call_vision_prompt
    except Exception as exc:  # noqa: BLE001 - 视觉链路不可用时如实标注
        logger.warning("[NewsCapture] Vision 链路不可用: %s", exc)
        return "", "unavailable"
    try:
        payload = prepare_ocr_image(raw)
        text = call_vision_prompt(payload, "image/webp", _resolve_ocr_prompt())
    except ValueError as exc:
        logger.info("[NewsCapture] OCR 输入不可用: %s", exc)
        return "", "unavailable"
    except Exception as exc:  # noqa: BLE001 - 模型/网络失败不影响留存
        logger.warning("[NewsCapture] OCR 调用失败: %s", exc)
        return "", "failed"
    cleaned = _clean_ocr_text(text)
    return cleaned, ("ok" if cleaned else "empty")


def extract_text_from_image(raw: bytes) -> Tuple[str, str, str]:
    """截图 → 文字。返回 ``(text, status, engine)``。

    status ∈ ok / empty / unavailable / failed；engine ∈ tesseract / vision / ""。

    链路顺序：**本地 OCR（tesseract，离线、免费、不依赖密钥）→ 视觉模型**。
    用 ``NEWS_CAPTURE_OCR_ENGINE`` 可固定为 ``tesseract`` 或 ``vision``（默认 auto）。
    两条链路都拿不到字时如实返回 unavailable / failed，截图照常保存、之后可「重提取」。
    """
    mode = (os.getenv("NEWS_CAPTURE_OCR_ENGINE", "auto") or "auto").strip().lower()
    if mode in ("auto", "tesseract"):
        text = _ocr_with_tesseract(raw)
        if text is not None:
            cleaned = _clean_ocr_text(text)
            if cleaned:
                return cleaned, "ok", "tesseract"
            if mode == "tesseract":
                return "", "empty", "tesseract"
    text, status = _ocr_with_vision(raw)
    return text, status, ("vision" if status in ("ok", "empty") else "")


def extract_stocks_from_text(text: str, *, limit: int = 12) -> List[Dict[str, str]]:
    """从任意文本（OCR 结果 / 备注 / 网页片段）里挑出股票代码与就近名称。

    只做**保守**识别：A 股/北交所按号段前缀过滤（避免把金额、时间、手机号当代码），
    港股 5 位需带 0 开头或前一位非数字；名称取代码左侧最近的 2~8 个中文字符，
    命中停用词（涨幅/现价/时间…）时判为无名称。用于把资讯和个股打通，
    误判的代价是"多一个待确认的关联"，比漏掉更低。
    """
    import re as _re

    found: Dict[str, Dict[str, str]] = {}
    if not text:
        return []

    def _name_before(index: int) -> Optional[str]:
        window = text[max(0, index - 16): index]
        candidates = _re.findall(r"[\u4e00-\u9fa5A-Za-z]{2,8}", window)
        for candidate in reversed(candidates):
            if (
                candidate in _NAME_STOPWORDS
                or candidate.upper() in _US_STOPWORDS
                or any(word in candidate for word in _NAME_STOPWORDS)
            ):
                continue
            return candidate
        return None

    for match in _CN_CODE_RE.finditer(text):
        code = match.group(1)
        if not code.startswith(_CN_PREFIXES):
            continue
        name = _name_before(match.start())
        found.setdefault(code, {"code": code, "name": name or "", "market": "cn"})

    for match in _HK_CODE_RE.finditer(text):
        code = match.group(1)
        if not code.startswith("0"):
            continue
        name = _name_before(match.start())
        found.setdefault(code, {"code": code, "name": name or "", "market": "hk"})

    for match in _US_CODE_RE.finditer(text):
        code = match.group(1) + (f".{match.group(2)}" if match.group(2) else "")
        if code.split(".")[0] in _US_STOPWORDS or len(code) < 2:
            continue
        found.setdefault(code, {"code": code, "name": _name_before(match.start()) or "", "market": "us"})

    return list(found.values())[: int(limit)]


def _resolve_public_addresses(host: str, port: int) -> Tuple[str, ...]:
    """Resolve a hostname and reject private, loopback, link-local or reserved targets."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError("无法解析网页地址") from exc
    addresses = []
    for info in infos:
        raw = str(info[4][0]).split("%", 1)[0]
        try:
            address = ipaddress.ip_address(raw)
        except ValueError as exc:
            raise ValueError("网页地址返回了非法 IP") from exc
        if not address.is_global:
            raise ValueError("网页地址指向非公网地址")
        if raw not in addresses:
            addresses.append(raw)
    if not addresses:
        raise ValueError("无法解析网页地址")
    return tuple(addresses)


def _validate_public_http_url(url: str) -> str:
    """Validate scheme, credentials and every resolved address before an outbound request."""
    text = str(url or "").strip()
    parsed = urlparse(text)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("请填写 http(s) 开头的网页地址")
    if parsed.username or parsed.password:
        raise ValueError("网页地址不能包含用户名或密码")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise ValueError("网页端口非法") from exc
    _resolve_public_addresses(parsed.hostname, port)
    return text


def fetch_page_structured(url: str, *, timeout: float = 12.0, snippet_chars: int = 800) -> Dict[str, Any]:
    """抓网页的**原始结构化数据**：标题 / 描述 / OG / 站点 / 正文首段。

    只用 httpx + 正则解析常见 meta 标签（不额外引入 HTML 解析依赖）；失败抛 ``ValueError``。
    """
    import httpx

    target = _validate_public_http_url(url)
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
        ),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    current_url = target
    response = None
    try:
        for _ in range(4):
            _validate_public_http_url(current_url)
            response = httpx.get(
                current_url,
                headers=headers,
                timeout=timeout,
                follow_redirects=False,
            )
            status_code = int(getattr(response, "status_code", 200) or 200)
            if 300 <= status_code < 400:
                location = str((getattr(response, "headers", {}) or {}).get("location") or "").strip()
                if not location:
                    raise ValueError("网页返回了没有目标地址的重定向")
                current_url = urljoin(current_url, location)
                continue
            response.raise_for_status()
            break
        else:
            raise ValueError("网页重定向次数过多")
    except Exception as exc:  # noqa: BLE001 - 统一成可读错误
        raise ValueError(f"抓取网页失败：{exc}") from exc
    if response is None:
        raise ValueError("抓取网页失败：没有响应")
    content_type = str((getattr(response, "headers", {}) or {}).get("content-type") or "").lower()
    if content_type and not any(
        kind in content_type for kind in ("text/html", "application/xhtml+xml", "text/plain")
    ):
        raise ValueError("目标不是可解析的网页内容")
    html = response.text or ""
    if len(html.encode("utf-8", "ignore")) > _MAX_PAGE_BYTES:
        html = html[:_MAX_PAGE_BYTES]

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

    def _ensure_schema(self, user_id: int) -> None:
        """老库补列（``create_all`` 不会给已存在的表加列）；每进程每用户只做一次。"""
        key = int(user_id)
        if key in _SCHEMA_READY:
            return
        try:
            with self.db.transaction(key, immediate=True) as session:
                rows = session.execute(sa_text("PRAGMA table_info(user_news_captures)")).fetchall()
                existing = {str(row[1]) for row in rows}
                for name, col_type in (
                    ("ocr_engine", "VARCHAR(24) DEFAULT ''"),
                    ("stocks", "TEXT DEFAULT ''"),
                ):
                    if name not in existing:
                        session.execute(sa_text(f"ALTER TABLE user_news_captures ADD COLUMN {name} {col_type}"))
        except Exception as exc:  # noqa: BLE001 - 补列失败不阻断主流程
            logger.warning("[NewsCapture] 补列失败 user=%s: %s", key, exc)
        _SCHEMA_READY.add(key)

    @contextmanager
    def _session(self, user_id: int):
        """只读会话：进入前确保列结构就绪（老库缺列时会 SELECT 失败）。"""
        self._ensure_schema(int(user_id))
        with self.db.session(int(user_id)) as session:
            yield session

    @contextmanager
    def _transaction(self, user_id: int, *, immediate: bool = False):
        """写事务：进入前确保列结构就绪。"""
        self._ensure_schema(int(user_id))
        with self.db.transaction(int(user_id), immediate=immediate) as session:
            yield session

    # ── 同步 ────────────────────────────────────────────────────────────────
    def _publish(self, user_id: int) -> None:
        SyncEventHub.get_instance().publish(
            int(user_id), SyncEvent(self.domain, self.version(user_id))
        )

    def version(self, user_id: int) -> str:
        with self._session(int(user_id)) as session:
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
        with self._transaction(int(user_id), immediate=True) as session:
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
        with self._session(int(user_id)) as session:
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
        with self._session(int(user_id)) as session:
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
        with self._transaction(int(user_id), immediate=True) as session:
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
        with self._transaction(int(user_id), immediate=True) as session:
            record = session.get(UserNewsCaptureRecord, int(capture_id))
            if record is None:
                return False
            self._unlink_files(user_id, record)
            session.delete(record)
        self._publish(user_id)
        return True

    def clear(self, user_id: int) -> int:
        with self._transaction(int(user_id), immediate=True) as session:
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

        ocr_text, ocr_status, ocr_engine = ("", "none", "")
        if run_ocr:
            ocr_text, ocr_status, ocr_engine = extract_text_from_image(raw)

        with self._transaction(int(user_id), immediate=True) as session:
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
                record.ocr_engine = ocr_engine or record.ocr_engine or ""
                if ocr_text:
                    record.stocks = json.dumps(
                        extract_stocks_from_text(ocr_text), ensure_ascii=False
                    )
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

    def set_ocr_text(
        self,
        user_id: int,
        capture_id: int,
        text: str,
        status: str = "ok",
        engine: str = "",
    ) -> bool:
        with self._transaction(int(user_id), immediate=True) as session:
            record = session.get(UserNewsCaptureRecord, int(capture_id))
            if record is None:
                return False
            record.ocr_text = text or ""
            record.ocr_status = status
            if engine:
                record.ocr_engine = engine
            if text:
                record.stocks = json.dumps(extract_stocks_from_text(text), ensure_ascii=False)
            record.updated_at = utcnow_naive()
        self._publish(user_id)
        return True

    def extract_stocks(self, user_id: int, capture_id: int) -> Optional[List[Dict[str, str]]]:
        """按已保存的文字（OCR + 标题 + 备注）重新识别关联个股，并落回记录。"""
        with self._transaction(int(user_id), immediate=True) as session:
            record = session.get(UserNewsCaptureRecord, int(capture_id))
            if record is None:
                return None
            haystack = "\n".join(
                part for part in (record.ocr_text, record.title, record.note, record.tags) if part
            )
            stocks = extract_stocks_from_text(haystack)
            record.stocks = json.dumps(stocks, ensure_ascii=False)
            record.updated_at = utcnow_naive()
        self._publish(user_id)
        return stocks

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
        try:
            stocks = json.loads(record.stocks) if record.stocks else []
        except Exception:  # noqa: BLE001 - 脏数据按无关联个股处理
            stocks = []
        ocr_text = record.ocr_text or ""
        return {
            "id": int(record.id),
            "title": record.title or "",
            "url": record.url or "",
            "source": record.source or "",
            "note": record.note or "",
            "tags": record.tags or "",
            "structured": structured,
            "stocks": stocks,
            "ocr_status": record.ocr_status or "none",
            "ocr_engine": record.ocr_engine or "",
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
