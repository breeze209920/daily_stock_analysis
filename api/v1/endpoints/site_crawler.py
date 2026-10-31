# -*- coding: utf-8 -*-
"""全站智能爬虫 HTTP 接口。

把 ``src/services/site_crawler`` 的全站抓取能力暴露为异步任务：
- ``POST /jobs`` 创建任务（同一时刻只跑一个，避免 2 核机器被 Chromium 拖垮）；
- ``GET  /jobs`` 列出最近任务；
- ``GET  /jobs/{job_id}`` 查询状态与实时统计；
- ``GET  /jobs/{job_id}/analysis`` 汇总已抓页面，返回页面清单与确定性洞察；
- ``GET  /jobs/{job_id}/download`` 下载 zip 结果集（原始内容 + 结构化数据 + manifest）。

任务在进程内后台线程执行，进程重启后历史任务记录丢失，但已导出的结果目录仍保留在
``data/crawler_runs``。
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from api.deps import require_platform_user
from src.services.site_crawler.config import CrawlConfig
from src.services.site_crawler.models import now_iso
from src.services.site_crawler.urls import normalize_url

logger = logging.getLogger(__name__)

router = APIRouter()

MAX_PAGES_LIMIT = 200
MAX_DEPTH_LIMIT = 5
MAX_ANALYSIS_PAGES = 200
_MAX_JOBS = 50
_PRIVATE_HOST_PREFIXES = ("127.", "10.", "192.168.", "169.254.", "localhost")


class SiteCrawlRequest(BaseModel):
    """一次全站抓取请求；默认值面向线上小规模、低风险抓取。"""

    url: str = Field(..., description="起始 URL，仅支持 http(s)")
    max_pages: int = Field(20, ge=1, le=MAX_PAGES_LIMIT)
    max_depth: int = Field(2, ge=0, le=MAX_DEPTH_LIMIT)
    navigation_mode: Literal["http", "browser"] = "http"
    llm_mode: Literal["off", "auto", "full"] = "off"
    respect_robots: bool = True
    follow_sitemaps: bool = True
    same_site_only: bool = True
    max_pagination_pages: int = Field(10, ge=0, le=50)
    request_interval: float = Field(0.5, ge=0.0, le=10.0)
    include_patterns: List[str] = Field(default_factory=list)
    exclude_patterns: List[str] = Field(default_factory=list)
    inline_html: bool = False


_JOBS: Dict[str, Dict[str, Any]] = {}
_LOCK = threading.Lock()
_SLOT = threading.BoundedSemaphore(max(1, int(os.getenv("DSA_SITE_CRAWLER_API_CONCURRENCY", "1") or 1)))


def _reject_internal_host(url: str) -> None:
    host = (urlparse(url).hostname or "").lower()
    if not host:
        raise HTTPException(status_code=400, detail="无效 URL：缺少主机名")
    if host.startswith(_PRIVATE_HOST_PREFIXES):
        raise HTTPException(status_code=400, detail="出于安全考虑，不允许抓取本机或内网地址")


def _build_config(body: SiteCrawlRequest) -> CrawlConfig:
    start_url = normalize_url(body.url)
    if not start_url:
        raise HTTPException(status_code=400, detail="无效 URL：仅支持 http(s) 绝对地址")
    _reject_internal_host(start_url)
    return CrawlConfig(
        start_url=start_url,
        max_pages=body.max_pages,
        max_depth=body.max_depth,
        navigation_mode=body.navigation_mode,
        llm_mode=body.llm_mode,
        respect_robots=body.respect_robots,
        follow_sitemaps=body.follow_sitemaps,
        same_site_only=body.same_site_only,
        max_pagination_pages=body.max_pagination_pages,
        request_interval=body.request_interval,
        include_patterns=list(body.include_patterns),
        exclude_patterns=list(body.exclude_patterns),
        inline_html=body.inline_html,
    )


def _prune_jobs() -> None:
    if len(_JOBS) <= _MAX_JOBS:
        return
    done = [
        (job.get("finishedAt") or "", job_id)
        for job_id, job in _JOBS.items()
        if job.get("status") in {"succeeded", "failed"}
    ]
    for _, job_id in sorted(done)[: len(_JOBS) - _MAX_JOBS]:
        _JOBS.pop(job_id, None)


def _snapshot(job_id: str, job: Dict[str, Any]) -> Dict[str, Any]:
    payload = {
        "jobId": job_id,
        "status": job.get("status"),
        "createdAt": job.get("createdAt"),
        "startedAt": job.get("startedAt"),
        "finishedAt": job.get("finishedAt"),
        "request": job.get("request"),
        "error": job.get("error"),
        "runDir": job.get("runDir"),
        "stats": {},
    }
    crawler = job.get("crawler")
    if crawler is not None:
        try:
            payload["stats"] = crawler.stats.to_dict()
        except Exception:  # noqa: BLE001 - 统计读取失败不影响状态查询
            payload["stats"] = {}
    if job.get("summary"):
        payload["summary"] = job["summary"]
    return payload


def _run_job(job_id: str) -> None:
    job = _JOBS.get(job_id)
    if job is None:
        _SLOT.release()
        return
    from src.services.site_crawler.engine import SiteCrawler

    job["status"] = "running"
    job["startedAt"] = now_iso()
    try:
        crawler = SiteCrawler(job["config"])
        job["crawler"] = crawler
        summary = crawler.crawl()
        job["summary"] = summary
        job["runDir"] = summary.get("runDir")
        job["status"] = "succeeded"
    except Exception as exc:  # noqa: BLE001 - 任务失败要回传给调用方
        job["status"] = "failed"
        job["error"] = f"{type(exc).__name__}: {exc}"
        logger.warning("[site-crawler-api] 任务 %s 失败: %s", job_id, job["error"])
    finally:
        job["finishedAt"] = now_iso()
        _SLOT.release()


def _spawn_thread(target, args, name: str) -> None:
    thread = threading.Thread(target=target, args=args, daemon=True, name=name)
    thread.start()


@router.post("/jobs", summary="创建全站抓取任务")
def create_job(body: SiteCrawlRequest, actor=Depends(require_platform_user)) -> Dict[str, Any]:
    del actor
    config = _build_config(body)
    if not _SLOT.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="已有抓取任务在运行，请稍后再试")
    job_id = uuid.uuid4().hex[:12]
    request_payload = body.model_dump()
    request_payload["url"] = config.start_url
    job: Dict[str, Any] = {
        "status": "queued",
        "createdAt": now_iso(),
        "request": request_payload,
        "config": config,
    }
    with _LOCK:
        _JOBS[job_id] = job
        _prune_jobs()
    try:
        _spawn_thread(_run_job, (job_id,), f"site-crawler-{job_id}")
    except Exception:
        _SLOT.release()
        _JOBS.pop(job_id, None)
        raise
    return _snapshot(job_id, job)


@router.get("/jobs", summary="列出最近的全站抓取任务")
def list_jobs(actor=Depends(require_platform_user)) -> Dict[str, Any]:
    del actor
    with _LOCK:
        items = [_snapshot(job_id, job) for job_id, job in _JOBS.items()]
    items.sort(key=lambda item: item.get("createdAt") or "", reverse=True)
    return {"items": items, "limit": _MAX_JOBS}


@router.get("/jobs/{job_id}", summary="查询全站抓取任务")
def get_job(job_id: str, actor=Depends(require_platform_user)) -> Dict[str, Any]:
    del actor
    job = _JOBS.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return _snapshot(job_id, job)


def _resolve_run_dir(job: Dict[str, Any]) -> Path:
    if job.get("status") != "succeeded":
        raise HTTPException(status_code=409, detail="任务尚未成功完成")
    run_dir_value = job.get("runDir")
    if not run_dir_value:
        raise HTTPException(status_code=404, detail="任务没有可用的产物")
    run_dir = Path(run_dir_value)
    if not run_dir.is_dir():
        raise HTTPException(status_code=404, detail="结果目录已被清理")
    return run_dir


def _read_jsonl(path: Path, limit: int) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    if not path.is_file() or limit <= 0:
        return rows
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                rows.append(parsed)
            if len(rows) >= limit:
                break
    return rows


def _count_by(rows: List[Dict[str, Any]], key: str) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for row in rows:
        value = row.get(key)
        if not value:
            continue
        label = str(value)
        counts[label] = counts.get(label, 0) + 1
    return dict(sorted(counts.items(), key=lambda item: item[1], reverse=True))


def _build_analysis(job_id: str, run_dir: Path, limit: int) -> Dict[str, Any]:
    structured_rows = _read_jsonl(run_dir / "structured.jsonl", MAX_ANALYSIS_PAGES)
    raw_rows = _read_jsonl(run_dir / "pages.jsonl", MAX_ANALYSIS_PAGES)
    if not structured_rows:
        raise HTTPException(status_code=404, detail="任务没有可分析的结构化数据")

    page_rows: List[Dict[str, Any]] = []
    for index, structured in enumerate(structured_rows):
        raw = raw_rows[index] if index < len(raw_rows) else {}
        extract = raw.get("extracted") or {}
        summary = (structured.get("structured") or {}).get("summary") or ""
        page_rows.append(
            {
                "url": structured.get("url") or "",
                "title": structured.get("title") or "",
                "depth": structured.get("depth"),
                "pageType": structured.get("pageType"),
                "priority": structured.get("priority"),
                "wordCount": int(extract.get("word_count") or 0),
                "summary": str(summary)[:300],
                "ok": bool(raw.get("ok", True)),
                "error": raw.get("error"),
            }
        )

    word_counts = [row["wordCount"] for row in page_rows if row["wordCount"] > 0]
    avg_words = round(sum(word_counts) / len(word_counts)) if word_counts else 0
    longest = sorted(
        (row for row in page_rows if row["wordCount"] > 0),
        key=lambda row: row["wordCount"],
        reverse=True,
    )[:5]
    ordered_pages = sorted(
        page_rows,
        key=lambda row: (int(row["depth"] or 0), -row["wordCount"]),
    )[:limit]

    insights = {
        "totalPages": len(page_rows),
        "pagesWithContent": len(word_counts),
        "avgWordCount": avg_words,
        "maxWordCount": max(word_counts) if word_counts else 0,
        "pageTypes": _count_by(page_rows, "pageType"),
        "priorities": _count_by(page_rows, "priority"),
        "longestPages": [
            {"title": row["title"], "url": row["url"], "wordCount": row["wordCount"]}
            for row in longest
        ],
    }

    return {
        "jobId": job_id,
        "runDir": str(run_dir),
        "generatedAt": now_iso(),
        "insights": insights,
        "pages": ordered_pages,
    }


@router.get("/jobs/{job_id}/analysis", summary="分析任务抓取结果")
def analyze_job(
    job_id: str,
    limit: int = Query(20, ge=1, le=MAX_ANALYSIS_PAGES),
    actor=Depends(require_platform_user),
) -> Dict[str, Any]:
    del actor
    job = _JOBS.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return _build_analysis(job_id, _resolve_run_dir(job), limit)


@router.get("/jobs/{job_id}/download", summary="下载任务结果 zip")
def download_job(job_id: str, actor=Depends(require_platform_user)) -> FileResponse:
    del actor
    job = _JOBS.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    run_dir = _resolve_run_dir(job)
    temp_dir = tempfile.mkdtemp(prefix="dsa_site_crawl_")
    archive_base = str(Path(temp_dir) / f"site-crawl-{job_id}")
    archive_path = shutil.make_archive(archive_base, "zip", root_dir=str(run_dir))
    return FileResponse(
        archive_path,
        filename=f"{run_dir.name}.zip",
        media_type="application/zip",
        background=BackgroundTask(shutil.rmtree, temp_dir, True),
    )
