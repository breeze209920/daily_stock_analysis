# -*- coding: utf-8 -*-
"""爬虫数据模型。

``ExtractedPage`` 是纯解析结果；``CrawlPage`` 在它之上补充抓取元数据与 LLM
处理结果。最终导出契约见 ``docs/site-crawler.md``。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


@dataclass
class PageLink:
    """页面中的一个链接或点击目标。"""

    url: str
    anchor: str = ""
    kind: str = "internal"  # internal|external|asset|pagination|click|dynamic
    rel: str = ""
    source: str = "a"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ExtractedPage:
    url: str
    title: str = ""
    meta: Dict[str, Any] = field(default_factory=dict)
    headings: List[Dict[str, Any]] = field(default_factory=list)
    text: str = ""
    main_text: str = ""
    paragraphs: List[str] = field(default_factory=list)
    tables: List[List[Dict[str, Any]]] = field(default_factory=list)
    links: List[PageLink] = field(default_factory=list)
    pagination_links: List[str] = field(default_factory=list)
    images: List[Dict[str, str]] = field(default_factory=list)
    json_ld: List[Any] = field(default_factory=list)
    dynamic_hints: Dict[str, Any] = field(default_factory=dict)
    language: str = ""
    word_count: int = 0
    priority: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["links"] = [link.to_dict() for link in self.links]
        return data


@dataclass
class CrawlPage:
    url: str
    final_url: str
    depth: int
    task_kind: str = "link"
    referrer: str = ""
    status_code: Optional[int] = None
    content_type: str = ""
    engine: str = "http"
    fetched_at: str = field(default_factory=now_iso)
    elapsed_ms: int = 0
    retries: int = 0
    ok: bool = True
    error: Optional[str] = None
    html: str = ""
    extract: Optional[ExtractedPage] = None
    llm: Dict[str, Any] = field(default_factory=dict)
    structured: Dict[str, Any] = field(default_factory=dict)
    links_out: List[Dict[str, Any]] = field(default_factory=list)

    def to_raw_dict(self, *, inline_html: bool = True) -> Dict[str, Any]:
        extract = self.extract.to_dict() if self.extract else {}
        return {
            "schemaVersion": 1,
            "url": self.url,
            "finalUrl": self.final_url,
            "depth": self.depth,
            "taskKind": self.task_kind,
            "referrer": self.referrer,
            "statusCode": self.status_code,
            "contentType": self.content_type,
            "engine": self.engine,
            "fetchedAt": self.fetched_at,
            "elapsedMs": self.elapsed_ms,
            "retries": self.retries,
            "ok": self.ok,
            "error": self.error,
            "html": self.html if inline_html else None,
            "extracted": extract,
            "llm": self.llm,
            "structured": self.structured,
        }

    def to_structured_dict(self) -> Dict[str, Any]:
        extract = self.extract
        return {
            "schemaVersion": 1,
            "url": self.url,
            "finalUrl": self.final_url,
            "depth": self.depth,
            "title": extract.title if extract else "",
            "meta": extract.meta if extract else {},
            "headings": extract.headings if extract else [],
            "pageType": (extract.priority.get("page_type") if extract else None),
            "priority": (extract.priority.get("level") if extract else None),
            "structured": self.structured,
            "llm": self.llm,
        }


@dataclass
class CrawlStats:
    start_url: str = ""
    site: str = ""
    started_at: str = field(default_factory=now_iso)
    finished_at: Optional[str] = None
    duration_seconds: float = 0.0
    pages_crawled: int = 0
    pages_failed: int = 0
    pages_skipped: int = 0
    requests_total: int = 0
    bytes_downloaded: int = 0
    links_discovered: int = 0
    links_followed: int = 0
    robots_blocked: int = 0
    sitemap_urls: int = 0
    max_depth_reached: int = 0
    pagination_pages: int = 0
    llm_calls: int = 0
    llm_failures: int = 0
    llm_fallbacks: int = 0
    dynamic_pages: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class CrawlFailure:
    url: str
    depth: int
    status_code: Optional[int]
    error: str
    engine: str = "http"
    blocked: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
