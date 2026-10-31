# -*- coding: utf-8 -*-
"""全站爬虫 HTTP 接口：任务生命周期、下载与安全校验。"""

from __future__ import annotations

import asyncio
import zipfile
from pathlib import Path

import pytest
from fastapi import HTTPException

from api.v1.endpoints import site_crawler as api


class _FakeCrawler:
    run_root: Path

    def __init__(self, config) -> None:
        self.config = config
        self.stats = _FakeStats()

    def crawl(self) -> dict:
        run_dir = self.run_root / "run"
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "pages.jsonl").write_text(
            '{"url": "https://example.com", "ok": true, "extracted": {"word_count": 120}}\n'
            '{"url": "https://example.com/about", "ok": true, "extracted": {"word_count": 30}}\n',
            encoding="utf-8",
        )
        (run_dir / "structured.jsonl").write_text(
            '{"url": "https://example.com", "title": "Home", "depth": 0, "pageType": "landing",'
            ' "priority": "high", "structured": {"summary": "首页"}}\n'
            '{"url": "https://example.com/about", "title": "About", "depth": 1, "pageType": "about",'
            ' "priority": "low", "structured": {"summary": "关于"}}\n',
            encoding="utf-8",
        )
        return {"runDir": str(run_dir), "stats": self.stats.to_dict()}


class _FakeStats:
    def to_dict(self) -> dict:
        return {"pagesCrawled": 3, "pagesFailed": 0, "stopReason": "done"}


@pytest.fixture(autouse=True)
def _reset_jobs(monkeypatch, tmp_path):
    api._JOBS.clear()
    monkeypatch.setattr(api, "_spawn_thread", lambda target, args, name: target(*args))
    _FakeCrawler.run_root = tmp_path
    yield
    api._JOBS.clear()


def _patch_crawler(monkeypatch) -> None:
    monkeypatch.setattr("src.services.site_crawler.engine.SiteCrawler", _FakeCrawler)


def test_create_and_query_job(monkeypatch) -> None:
    _patch_crawler(monkeypatch)
    result = api.create_job(api.SiteCrawlRequest(url="https://example.com", max_pages=5), actor=None)
    assert result["status"] == "succeeded"
    assert result["request"]["max_pages"] == 5

    detail = api.get_job(result["jobId"], actor=None)
    assert detail["status"] == "succeeded"
    assert detail["stats"]["pagesCrawled"] == 3
    assert detail["runDir"].endswith("run")

    listing = api.list_jobs(actor=None)
    assert listing["items"][0]["jobId"] == result["jobId"]


def test_download_job_returns_zip(monkeypatch) -> None:
    _patch_crawler(monkeypatch)
    result = api.create_job(api.SiteCrawlRequest(url="https://example.com"), actor=None)
    response = api.download_job(result["jobId"], actor=None)
    archive = Path(response.path)
    assert archive.exists()
    with zipfile.ZipFile(archive) as bundle:
        assert "pages.jsonl" in bundle.namelist()
    assert response.background is not None
    asyncio.run(response.background())


def test_download_requires_success(monkeypatch) -> None:
    result = api.create_job(api.SiteCrawlRequest(url="https://example.com"), actor=None)
    job = api._JOBS[result["jobId"]]
    job["status"] = "running"
    with pytest.raises(HTTPException) as exc:
        api.download_job(result["jobId"], actor=None)
    assert exc.value.status_code == 409


def test_invalid_and_internal_urls_rejected(monkeypatch) -> None:
    with pytest.raises(HTTPException) as exc:
        api.create_job(api.SiteCrawlRequest(url="ftp://example.com"), actor=None)
    assert exc.value.status_code == 400

    with pytest.raises(HTTPException) as exc:
        api.create_job(api.SiteCrawlRequest(url="http://127.0.0.1:8000"), actor=None)
    assert exc.value.status_code == 400


def test_concurrent_jobs_rejected() -> None:
    assert api._SLOT.acquire(blocking=False)
    try:
        with pytest.raises(HTTPException) as exc:
            api.create_job(api.SiteCrawlRequest(url="https://example.com"), actor=None)
        assert exc.value.status_code == 409
    finally:
        api._SLOT.release()


def test_analysis_summarizes_pages(monkeypatch) -> None:
    _patch_crawler(monkeypatch)
    result = api.create_job(api.SiteCrawlRequest(url="https://example.com"), actor=None)
    analysis = api.analyze_job(result["jobId"], limit=20, actor=None)
    insights = analysis["insights"]
    assert insights["totalPages"] == 2
    assert insights["avgWordCount"] == 75
    assert insights["pageTypes"] == {"landing": 1, "about": 1}
    assert insights["longestPages"][0]["wordCount"] == 120
    assert [page["depth"] for page in analysis["pages"]] == [0, 1]


def test_analysis_requires_success(monkeypatch) -> None:
    result = api.create_job(api.SiteCrawlRequest(url="https://example.com"), actor=None)
    job = api._JOBS[result["jobId"]]
    job["status"] = "running"
    with pytest.raises(HTTPException) as exc:
        api.analyze_job(result["jobId"], limit=20, actor=None)
    assert exc.value.status_code == 409


def test_unknown_job_returns_404() -> None:
    with pytest.raises(HTTPException) as exc:
        api.get_job("missing", actor=None)
    assert exc.value.status_code == 404
