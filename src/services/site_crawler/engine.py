# -*- coding: utf-8 -*-
"""全站 BFS 爬取引擎。

覆盖链路：
- robots.txt 与 sitemap 发现；
- 同站链接自动入队，按深度/页数封顶；
- 分页序列（同深度）与「下一页」兜底推导；
- 动态加载提示（浏览器模式已滚动/点击，HTTP 模式记录 data-url）；
- LLM 页面处理、反爬建议与确定性降级；
- 逐页增量导出。
"""

from __future__ import annotations

import logging
import re
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Dict, List, Optional
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree

from .config import CrawlConfig
from .exporter import RunWriter
from .extractor import PageExtractor, apply_rules
from .fetcher import FetchResult, HybridFetcher, build_fetcher
from .llm import LLMAdvisor
from .models import CrawlFailure, CrawlPage, CrawlStats, now_iso
from .urls import (
    filter_urls,
    host_of,
    is_asset_url,
    is_same_site,
    next_page_url,
    normalize_url,
    origin_of,
    page_param_name,
)

logger = logging.getLogger(__name__)


@dataclass
class _Task:
    url: str
    depth: int
    kind: str = "link"  # seed|link|sitemap|pagination|dynamic
    referrer: str = ""
    group: str = ""
    sequence: int = 0


class SiteCrawler:
    def __init__(self, config: CrawlConfig) -> None:
        self.config = config
        self.config.validate()
        self.fetcher: HybridFetcher = build_fetcher(config)
        self.extractor = PageExtractor(allow_subdomains=config.allow_subdomains)
        self.advisor = LLMAdvisor(
            mode=config.llm_mode,
            model=config.llm_model,
            max_pages=config.llm_max_pages,
            timeout=config.llm_timeout,
        )
        self.include_regexes = self._compile_patterns(config.include_patterns, "include")
        self.exclude_regexes = self._compile_patterns(config.exclude_patterns, "exclude")
        self.queue: deque[_Task] = deque()
        self.visited: set[str] = set()
        self._queued_urls: set[str] = set()
        self._robots: Optional[RobotFileParser] = None
        self._robots_origin = ""
        self._robots_delay = 0.0
        self._robots_blocked_urls: set[str] = set()
        self._pagination_counts: Dict[str, int] = {}
        self._extra_delay = 0.0
        self._stop_reason: Optional[str] = None
        self.anti_crawl_events: List[Dict[str, Any]] = []
        self.pages: List[CrawlPage] = []
        self.failures: List[CrawlFailure] = []
        self.stats = CrawlStats(start_url=config.start_url, site=host_of(config.start_url))
        self.writer: Optional[RunWriter] = None
        self.summary: Dict[str, Any] = {}
        self._sitemap_files: List[str] = []

    def crawl(self) -> Dict[str, Any]:
        self.stats.started_at = now_iso()
        started = time.perf_counter()
        self.writer = RunWriter(self.config)
        try:
            self._load_robots()
            self._enqueue(self.config.start_url, depth=0, kind="seed")
            if self.config.follow_sitemaps:
                self._discover_sitemaps()
            self._run_loop()
        except Exception:
            self._stop_reason = self._stop_reason or "exception"
            raise
        finally:
            self.fetcher.close()
            self.stats.finished_at = now_iso()
            self.stats.duration_seconds = round(time.perf_counter() - started, 3)
            manifest = self._finalize_writer()
            self.summary = {
                "runDir": str(self.writer.run_dir),
                "stats": self.stats.to_dict(),
                "failures": [failure.to_dict() for failure in self.failures],
                "llm": self.advisor.stats,
                "robots": {
                    "respect": self.config.respect_robots,
                    "loaded": self._robots is not None,
                    "crawlDelay": self._robots_delay,
                    "blocked": self.stats.robots_blocked,
                },
                "sitemaps": {"files": self._sitemap_files, "urls": self.stats.sitemap_urls},
                "paginationGroups": len(self._pagination_counts),
                "antiCrawlEvents": self.anti_crawl_events,
                "stopReason": self._stop_reason,
                "manifest": manifest,
            }
        return self.summary

    # ── 调度 ──────────────────────────────────────────────────────────────

    def _run_loop(self) -> None:
        while self.queue:
            if self._stop_reason:
                break
            if self.stats.pages_crawled >= self.config.max_pages:
                self._stop_reason = "max-pages"
                break
            task = self.queue.popleft()
            if task.url in self.visited:
                continue
            self.visited.add(task.url)
            if task.depth > self.config.max_depth:
                self.stats.pages_skipped += 1
                continue
            if not self._is_allowed(task.url, record_robots=True):
                self.stats.pages_skipped += 1
                continue

            self.stats.max_depth_reached = max(self.stats.max_depth_reached, task.depth)
            result = self.fetcher.fetch(task.url, extra_delay=self._extra_delay)
            self.stats.requests_total += 1
            self.stats.bytes_downloaded += result.bytes
            if not result.ok:
                self._record_failure(task, result)
                if result.blocked:
                    self._handle_block(result)
                continue
            if not self._is_html(result):
                self.stats.pages_skipped += 1
                self.failures.append(
                    CrawlFailure(
                        url=task.url,
                        depth=task.depth,
                        status_code=result.status_code,
                        error=f"非 HTML 内容: {result.content_type or 'unknown'}",
                        engine=result.engine,
                    )
                )
                continue

            page = self._build_page(task, result)
            if page is None:
                continue
            self.pages.append(page)
            self.stats.pages_crawled += 1
            if self.writer is not None:
                self.writer.write_page(page, inline_html=self.config.inline_html)
            self._expand_links(page, task)
            if self.writer is not None:
                self.writer.pages_written = self.stats.pages_crawled

        if self.stats.pages_crawled >= self.config.max_pages and not self._stop_reason:
            self._stop_reason = "max-pages"
        if not self._stop_reason:
            self._stop_reason = "done"

    def _build_page(self, task: _Task, result: FetchResult) -> Optional[CrawlPage]:
        extract = self.extractor.extract(task.url, result.text, final_url=result.final_url)
        llm_result = self.advisor.process_page(
            extract,
            result.text,
            final_url=result.final_url,
            page_index=self.stats.pages_crawled + 1,
        )
        rules = llm_result.get("extractionRules") or {}
        structured_fields = apply_rules(result.text, rules) if rules else {}
        structured = dict(llm_result.get("structured") or {})
        if structured_fields:
            structured["fields"] = structured_fields
        if llm_result.get("source") == "llm":
            self.stats.llm_calls = self.advisor.calls
            self.stats.llm_failures = self.advisor.failures
        elif llm_result.get("source") in {"llm-error", "unavailable", "limit"}:
            self.stats.llm_fallbacks = self.advisor.fallbacks
        if extract.dynamic_hints.get("loadMoreButtons") or extract.dynamic_hints.get("hasInfiniteScroll"):
            self.stats.dynamic_pages += 1

        links_out = [link.to_dict() for link in extract.links]
        return CrawlPage(
            url=task.url,
            final_url=result.final_url or task.url,
            depth=task.depth,
            task_kind=task.kind,
            referrer=task.referrer,
            status_code=result.status_code,
            content_type=result.content_type,
            engine=result.engine,
            elapsed_ms=result.elapsed_ms,
            retries=result.retries,
            ok=True,
            html=result.text,
            extract=extract,
            llm=llm_result,
            structured=structured,
            links_out=links_out,
        )

    def _expand_links(self, page: CrawlPage, task: _Task) -> None:
        if page.extract is None:
            return
        links = page.extract.links
        self.stats.links_discovered += len(links)
        next_depth = task.depth + 1
        pagination_group = task.group or task.url

        for link in links:
            if link.kind == "pagination":
                if self._enqueue_pagination(link.url, task.depth, page.url, pagination_group):
                    self.stats.links_followed += 1
            elif link.kind == "internal":
                if self._enqueue(link.url, next_depth, "link", referrer=page.url):
                    self.stats.links_followed += 1
            elif link.kind == "external" and not self.config.same_site_only:
                if self._enqueue(link.url, next_depth, "link", referrer=page.url):
                    self.stats.links_followed += 1
            elif link.kind in {"click", "dynamic"} and link.url:
                if self._enqueue(link.url, next_depth, "dynamic", referrer=page.url):
                    self.stats.links_followed += 1

        for dynamic_url in page.extract.dynamic_hints.get("dataUrls") or []:
            if self._enqueue(dynamic_url, next_depth, "dynamic", referrer=page.url):
                self.stats.links_followed += 1

        # 页面没有可点击「下一页」时，按 ?page=N 兜底；仍受 max_pagination_pages 限制。
        if not page.extract.pagination_links and page_param_name(page.url):
            candidate = next_page_url(page.url)
            if candidate:
                self._enqueue_pagination(candidate, task.depth, page.url, pagination_group)

    def _enqueue(
        self,
        url: str,
        depth: int,
        kind: str,
        *,
        referrer: str = "",
        group: str = "",
        sequence: int = 0,
    ) -> bool:
        normalized = normalize_url(url)
        if not normalized or normalized in self._queued_urls:
            return False
        if depth > self.config.max_depth:
            self.stats.pages_skipped += 1
            return False
        if not self._is_allowed(normalized, record_robots=True):
            self.stats.pages_skipped += 1
            return False
        self._queued_urls.add(normalized)
        self.queue.append(
            _Task(
                url=normalized,
                depth=depth,
                kind=kind,
                referrer=referrer,
                group=group,
                sequence=sequence,
            )
        )
        return True

    def _enqueue_pagination(self, url: str, depth: int, referrer: str, group: str) -> bool:
        count = self._pagination_counts.get(group, 0)
        if count >= self.config.max_pagination_pages:
            self.stats.pages_skipped += 1
            return False
        added = self._enqueue(
            url,
            depth,
            "pagination",
            referrer=referrer,
            group=group,
            sequence=count + 1,
        )
        if added:
            self._pagination_counts[group] = count + 1
            self.stats.pagination_pages += 1
        return added

    # ── 过滤与合规 ────────────────────────────────────────────────────────

    def _is_allowed(self, url: str, *, record_robots: bool = False) -> bool:
        if is_asset_url(url):
            return False
        if self.config.same_site_only and not is_same_site(
            url, self.config.start_url, allow_subdomains=self.config.allow_subdomains
        ):
            return False
        if self.include_regexes and not any(regex.search(url) for regex in self.include_regexes):
            return False
        if any(regex.search(url) for regex in self.exclude_regexes):
            return False
        if self.config.respect_robots and not self._robots_allowed(url):
            if record_robots and url not in self._robots_blocked_urls:
                self._robots_blocked_urls.add(url)
                self.stats.robots_blocked += 1
            return False
        return True

    def _robots_allowed(self, url: str) -> bool:
        if self._robots is None:
            return True
        try:
            return self._robots.can_fetch(self.config.user_agent, url)
        except Exception:  # noqa: BLE001 - robots 解析异常时按允许处理
            return True

    def _load_robots(self) -> None:
        if not self.config.respect_robots:
            return
        origin = origin_of(self.config.start_url)
        if not origin:
            return
        self._robots_origin = origin
        text = self.fetcher.fetch_text(f"{origin}/robots.txt")
        if not text:
            return
        try:
            parser = RobotFileParser()
            parser.set_url(f"{origin}/robots.txt")
            parser.parse(text.splitlines())
            self._robots = parser
            try:
                delay = parser.crawl_delay(self.config.user_agent) or parser.crawl_delay("*")
            except Exception:  # noqa: BLE001
                delay = None
            self._robots_delay = float(delay or 0.0)
            if self._robots_delay > 0:
                self.fetcher.limiter.interval = max(self.fetcher.limiter.interval, self._robots_delay)
        except Exception as exc:  # noqa: BLE001 - robots 失败不阻断抓取
            logger.warning("[site-crawler] robots.txt 解析失败: %s", exc)

    def _discover_sitemaps(self) -> None:
        origin = origin_of(self.config.start_url)
        if not origin:
            return
        candidates: List[str] = []
        if self._robots is not None:
            try:
                candidates.extend(self._robots.site_maps() or [])
            except Exception:  # noqa: BLE001
                pass
        candidates.extend([f"{origin}/sitemap.xml", f"{origin}/sitemap_index.xml"])
        files = filter_urls(candidates)[:6]
        page_locs: List[str] = []
        sitemap_loc_seen: set[str] = set()
        files_processed = 0
        for sitemap_url in files:
            if files_processed >= 3:
                break
            if not is_same_site(sitemap_url, self.config.start_url, allow_subdomains=self.config.allow_subdomains):
                continue
            files_processed += 1
            text = self.fetcher.fetch_text(sitemap_url)
            if not text:
                continue
            try:
                root = ElementTree.fromstring(text.encode("utf-8"))
            except ElementTree.ParseError:
                continue
            kind, locs = self._parse_sitemap(root)
            self._sitemap_files.append(sitemap_url)
            if kind == "index":
                for child in locs[:3]:
                    child = normalize_url(child)
                    if not child or child in sitemap_loc_seen:
                        continue
                    sitemap_loc_seen.add(child)
                    child_text = self.fetcher.fetch_text(child)
                    if not child_text:
                        continue
                    try:
                        child_root = ElementTree.fromstring(child_text.encode("utf-8"))
                    except ElementTree.ParseError:
                        continue
                    _, child_locs = self._parse_sitemap(child_root)
                    page_locs.extend(child_locs)
            else:
                page_locs.extend(locs)
            if len(page_locs) >= self.config.max_pages * 3:
                break

        for loc in filter_urls(page_locs)[: self.config.max_pages * 3]:
            if self._enqueue(loc, depth=1, kind="sitemap", referrer="sitemap"):
                self.stats.sitemap_urls += 1

    def _parse_sitemap(self, root: ElementTree.Element) -> tuple[str, List[str]]:
        tag = str(root.tag).split("}")[-1].lower()
        locs: List[str] = []
        for node in root.iter():
            if str(node.tag).split("}")[-1].lower() == "loc" and node.text:
                locs.append(node.text.strip())
        if tag == "sitemapindex":
            return "index", locs
        return "urlset", locs

    # ── 失败与反爬 ────────────────────────────────────────────────────────

    def _record_failure(self, task: _Task, result: FetchResult) -> None:
        self.stats.pages_failed += 1
        self.failures.append(
            CrawlFailure(
                url=task.url,
                depth=task.depth,
                status_code=result.status_code,
                error=result.error or "unknown error",
                engine=result.engine,
                blocked=result.blocked,
            )
        )

    def _handle_block(self, result: FetchResult) -> None:
        advice = self.advisor.advise_blocked(
            url=result.url,
            status=result.status_code,
            headers=result.headers,
            snippet=result.text,
        )
        self.anti_crawl_events.append(
            {
                "url": result.url,
                "status": result.status_code,
                **advice,
            }
        )
        action = advice.get("action")
        if action == "slow_down":
            multiplier = float(advice.get("delayMultiplier") or 1.5)
            self.fetcher.limiter.multiplier = min(20.0, self.fetcher.limiter.multiplier * multiplier)
            self._extra_delay = min(10.0, self._extra_delay + 0.3)
        elif action == "rotate_user_agent":
            self.fetcher.rotate_user_agent()
        elif action == "use_browser":
            self.fetcher.use_browser()
            self.config.navigation_mode = "browser"
        elif action == "stop":
            self._stop_reason = f"anti-crawl: {advice.get('reason') or 'stopped by LLM'}"

    # ── 收尾 ──────────────────────────────────────────────────────────────

    def _finalize_writer(self) -> Dict[str, Any]:
        if self.writer is None:
            return {}
        extra = {
            "llm": self.advisor.stats,
            "robots": {
                "respect": self.config.respect_robots,
                "loaded": self._robots is not None,
                "crawlDelay": self._robots_delay,
                "blockedUrls": sorted(self._robots_blocked_urls)[:100],
            },
            "sitemaps": {"files": self._sitemap_files, "urls": self.stats.sitemap_urls},
            "paginationGroups": {
                key: value for key, value in self._pagination_counts.items()
            },
            "antiCrawlEvents": self.anti_crawl_events,
            "stopReason": self._stop_reason,
        }
        return self.writer.finalize(
            config=self.config,
            stats=self.stats,
            failures=self.failures,
            extra=extra,
        )

    @staticmethod
    def _is_html(result: FetchResult) -> bool:
        content_type = (result.content_type or "").lower()
        if "text/html" in content_type or "application/xhtml" in content_type:
            return True
        if content_type and not any(item in content_type for item in ("text/plain", "application/octet-stream")):
            return False
        sample = (result.text or "")[:1000].lower()
        return "<html" in sample or "<!doctype html" in sample

    @staticmethod
    def _compile_patterns(patterns: List[str], label: str) -> List[re.Pattern[str]]:
        compiled: List[re.Pattern[str]] = []
        for pattern in patterns:
            try:
                compiled.append(re.compile(pattern))
            except re.error as exc:
                raise ValueError(f"{label} 正则无效 {pattern!r}: {exc}") from exc
        return compiled
