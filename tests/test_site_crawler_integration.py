# -*- coding: utf-8 -*-
"""全站爬虫离线集成测试：本地 HTTP 服务覆盖 robots、sitemap、深度与分页。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import pytest

from src.services.site_crawler.config import CrawlConfig
from src.services.site_crawler.engine import SiteCrawler


class _Handler(BaseHTTPRequestHandler):
    server_version = "TestSite/1.0"

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 约定
        server = self.server
        base = getattr(server, "base_url", "")
        parsed = urlparse(self.path)
        raw_path = parsed.path
        full_path = self.path

        if raw_path == "/robots.txt":
            body = (
                "User-agent: *\n"
                "Disallow: /private\n"
                f"Sitemap: {base}/sitemap.xml\n"
            )
            self._send(body, "text/plain; charset=utf-8")
            return
        if raw_path == "/sitemap.xml":
            body = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                f"<url><loc>{base}/sitemap-page</loc></url>"
                "</urlset>"
            )
            self._send(body, "application/xml; charset=utf-8")
            return

        pages = getattr(server, "pages", {})
        body = pages.get(full_path) or pages.get(raw_path)
        if body is None:
            self._send("<html><body>not found</body></html>", "text/html; charset=utf-8", status=404)
            return
        self._send(body, "text/html; charset=utf-8")

    def _send(self, body: str, content_type: str, status: int = 200) -> None:
        payload = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args) -> None:  # noqa: ANN002 - 静默测试服务日志
        return


@pytest.fixture()
def local_site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.base_url = f"http://127.0.0.1:{server.server_port}"
    server.pages = {
        "/": (
            "<html><body><main><h1>首页</h1>"
            '<a href="/a">A</a> <a href="/b">B</a> <a href="/list">列表</a> '
            '<a href="/private">私密</a> <a href="/sitemap-page">站点地图页</a> '
            '<a href="https://other.example/x">外站</a>'
            "</main></body></html>"
        ),
        "/a": (
            "<html><body><main><h1>A</h1><p>第一层内容。</p>"
            '<a href="/a/child">子页</a><div data-url="/dynamic/1">动态</div>'
            "</main></body></html>"
        ),
        "/a/child": (
            "<html><body><main><h1>子页</h1><p>第二层内容。</p>"
            '<a href="/a/grand">第三层</a>'
            "</main></body></html>"
        ),
        "/a/grand": "<html><body><main><h1>第三层</h1><p>不应被爬取。</p></main></body></html>",
        "/b": "<html><body><main><h1>B</h1><p>B 页面内容。</p></main></body></html>",
        "/list": (
            "<html><body><main><h1>列表第 1 页</h1><p>列表页内容。</p>"
            '<a href="?page=2">第 2 页</a> <a href="?page=3">第 3 页</a>'
            "</main></body></html>"
        ),
        "/list?page=2": (
            "<html><body><main><h1>列表第 2 页</h1><p>第二页内容。</p>"
            '<a href="?page=3">第 3 页</a>'
            "</main></body></html>"
        ),
        "/private": "<html><body><main><h1>私密</h1><p>robots 禁止。</p></main></body></html>",
        "/sitemap-page": "<html><body><main><h1>站点地图页</h1><p>来自 sitemap。</p></main></body></html>",
        "/dynamic/1": "<html><body><main><h1>动态页</h1><p>来自 data-url。</p></main></body></html>",
    }
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def test_crawler_discovers_pages_respects_robots_depth_and_pagination(local_site, tmp_path):
    config = CrawlConfig(
        start_url=f"{local_site.base_url}/",
        max_pages=20,
        max_depth=2,
        request_interval=0.0,
        request_jitter=0.0,
        timeout=5.0,
        max_retries=0,
        respect_robots=True,
        follow_sitemaps=True,
        max_pagination_pages=1,
        llm_mode="off",
        output_dir=str(tmp_path),
    )
    crawler = SiteCrawler(config)
    summary = crawler.crawl()
    crawled = {page.url for page in crawler.pages}

    assert f"{local_site.base_url}/" in crawled
    assert f"{local_site.base_url}/a" in crawled
    assert f"{local_site.base_url}/a/child" in crawled
    assert f"{local_site.base_url}/b" in crawled
    assert f"{local_site.base_url}/list" in crawled
    assert f"{local_site.base_url}/list?page=2" in crawled
    assert f"{local_site.base_url}/sitemap-page" in crawled
    assert f"{local_site.base_url}/dynamic/1" in crawled

    # 深度上限：A 的子页深度 2 可抓，孙页深度 3 不抓
    assert f"{local_site.base_url}/a/grand" not in crawled
    # robots 禁止
    assert f"{local_site.base_url}/private" not in crawled
    assert summary["stats"]["robots_blocked"] >= 1
    # 分页上限：只额外跟进 1 页
    assert f"{local_site.base_url}/list?page=3" not in crawled
    # 跨站链接只记录不抓取
    assert "https://other.example/x" not in crawled

    stats = summary["stats"]
    assert stats["pages_crawled"] == len(crawler.pages)
    assert summary["llm"]["calls"] == 0
    assert summary["stopReason"] in {"done", "max-pages"}

    run_dir = Path(summary["runDir"])
    raw_lines = (run_dir / "pages.jsonl").read_text(encoding="utf-8").splitlines()
    structured_lines = (run_dir / "structured.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(raw_lines) == stats["pages_crawled"]
    assert len(structured_lines) == stats["pages_crawled"]
    first = json.loads(raw_lines[0])
    assert first["html"].startswith("<html>")
    assert first["extracted"]["title"]
    structured_first = json.loads(structured_lines[0])
    assert structured_first["structured"]["body"]
    assert (run_dir / "pages.csv").exists()
    assert (run_dir / "links.csv").exists()
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["stats"]["pages_crawled"] == stats["pages_crawled"]
    assert manifest["extra"]["robots"]["loaded"] is True


def test_crawler_can_disable_robots_and_external_follow(local_site, tmp_path):
    config = CrawlConfig(
        start_url=f"{local_site.base_url}/",
        max_pages=50,
        max_depth=1,
        request_interval=0.0,
        request_jitter=0.0,
        timeout=5.0,
        max_retries=0,
        respect_robots=False,
        follow_sitemaps=False,
        same_site_only=False,
        llm_mode="off",
        output_dir=str(tmp_path),
    )
    crawler = SiteCrawler(config)
    summary = crawler.crawl()
    crawled = {page.url for page in crawler.pages}
    assert f"{local_site.base_url}/private" in crawled
    # 跨站页面不可达（本地服务不会响应 other.example），但会被记录为失败/跳过
    assert summary["stats"]["pages_crawled"] >= 4
