# -*- coding: utf-8 -*-
"""网络抓取层：HTTP 优先，可选 Playwright 浏览器渲染与点击。

设计原则：
- HTTP 路径自带限速、重试、指数退避与 429/403 识别；
- 浏览器路径只做「增强」：滚动、点击「加载更多」、收集异步请求，失败自动退回 HTTP；
- 所有异常都收敛成 ``FetchResult``，由引擎记录失败并继续跑，不中断整站任务。
"""

from __future__ import annotations

import email.utils
import random
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import httpx

from .config import CrawlConfig
from .urls import host_of

RETRY_STATUSES = {408, 425, 429, 500, 502, 503, 504}
BLOCKED_STATUSES = {401, 403, 406, 429}
CAPTCHA_MARKERS = (
    "captcha",
    "cf-challenge",
    "cloudflare",
    "访问验证",
    "人机验证",
    "安全验证",
    "请稍后再试",
    "too many requests",
)

_UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
]

_BROWSER_SLOT = threading.BoundedSemaphore(1)


@dataclass
class FetchResult:
    url: str
    final_url: str = ""
    status_code: Optional[int] = None
    ok: bool = False
    content_type: str = ""
    text: str = ""
    engine: str = "http"
    elapsed_ms: int = 0
    retries: int = 0
    error: Optional[str] = None
    blocked: bool = False
    headers: Dict[str, str] = field(default_factory=dict)
    bytes: int = 0
    async_urls: List[str] = field(default_factory=list)
    clicks: List[str] = field(default_factory=list)
    scroll_steps: int = 0


class RateLimiter:
    """按 host 串行限速，可被反爬建议动态放大间隔。"""

    def __init__(self, interval: float, jitter: float) -> None:
        self.interval = max(0.0, float(interval))
        self.jitter = max(0.0, float(jitter))
        self.multiplier = 1.0
        self._last: Dict[str, float] = {}
        self._lock = threading.Lock()

    def wait(self, url: str, *, extra_delay: float = 0.0) -> float:
        host = host_of(url) or "_default"
        required = self.interval * self.multiplier
        if self.jitter:
            required += random.uniform(0.0, self.jitter)
        required = max(0.0, required + extra_delay)
        with self._lock:
            last = self._last.get(host)
            now = time.monotonic()
            delay = 0.0 if last is None else max(0.0, required - (now - last))
            self._last[host] = now + delay
        if delay > 0:
            time.sleep(delay)
        return delay


def _retry_after_seconds(headers: Dict[str, str]) -> Optional[float]:
    raw = headers.get("retry-after") or headers.get("Retry-After")
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        parsed = email.utils.parsedate_to_datetime(raw)
        return max(0.0, parsed.timestamp() - time.time())
    except (TypeError, ValueError, OverflowError):
        return None


def _looks_blocked(status_code: int, text: str) -> bool:
    if status_code in BLOCKED_STATUSES:
        return True
    if status_code != 200:
        return False
    sample = (text or "")[:20_000].lower()
    return any(marker in sample for marker in CAPTCHA_MARKERS)


class HttpFetcher:
    def __init__(self, config: CrawlConfig, limiter: RateLimiter) -> None:
        self.config = config
        self.limiter = limiter
        self._user_agent_index = 0
        self._client = httpx.Client(
            follow_redirects=True,
            timeout=httpx.Timeout(config.timeout),
            headers={
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
            },
        )

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:  # noqa: BLE001 - 关闭失败不影响主流程
            pass

    def current_user_agent(self) -> str:
        if self.config.user_agent and "DSA-SiteCrawler" in self.config.user_agent:
            return self.config.user_agent
        return _UA_POOL[self._user_agent_index % len(_UA_POOL)]

    def rotate_user_agent(self) -> str:
        self._user_agent_index = (self._user_agent_index + 1) % (len(_UA_POOL) + 1)
        return self.current_user_agent()

    def fetch(self, url: str, *, extra_delay: float = 0.0) -> FetchResult:
        result = FetchResult(url=url)
        started = time.perf_counter()
        attempts = 0
        for attempt in range(self.config.max_retries + 1):
            attempts = attempt
            self.limiter.wait(url, extra_delay=extra_delay)
            try:
                response = self._client.get(url, headers={"User-Agent": self.current_user_agent()})
            except Exception as exc:  # noqa: BLE001 - 网络异常按重试处理
                result.error = f"{type(exc).__name__}: {str(exc)[:200]}"
                if attempt < self.config.max_retries:
                    self._sleep_backoff(attempt)
                    continue
                break

            result.status_code = response.status_code
            result.final_url = str(response.url)
            result.headers = dict(response.headers)
            result.content_type = response.headers.get("content-type", "")
            result.bytes = len(response.content or b"")
            text = self._response_text(response)
            if result.bytes > self.config.max_html_bytes:
                text = text[: self.config.max_html_bytes]
                result.error = f"响应超过 {self.config.max_html_bytes} 字节，已截断"
            result.text = text
            result.ok = response.status_code < 400 and bool(text)
            result.blocked = _looks_blocked(response.status_code, text)
            result.elapsed_ms = int((time.perf_counter() - started) * 1000)
            result.retries = attempts
            if result.ok:
                return result
            if result.blocked and response.status_code not in RETRY_STATUSES:
                return result
            if response.status_code in RETRY_STATUSES and attempt < self.config.max_retries:
                retry_after = _retry_after_seconds(result.headers)
                self._sleep_backoff(attempt, retry_after)
                continue
            if not result.error:
                result.error = f"HTTP {response.status_code}"
            return result

        result.elapsed_ms = int((time.perf_counter() - started) * 1000)
        result.retries = attempts
        return result

    def fetch_text(self, url: str) -> str:
        result = self.fetch(url)
        return result.text if result.ok else ""

    def _response_text(self, response: httpx.Response) -> str:
        try:
            return response.text or ""
        except Exception:  # noqa: BLE001 - 编码异常时退回字节解码
            try:
                return (response.content or b"").decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                return ""

    def _sleep_backoff(self, attempt: int, retry_after: Optional[float] = None) -> None:
        if retry_after is not None:
            if retry_after > 30:
                retry_after = 30.0
            time.sleep(retry_after)
            return
        time.sleep(min(8.0, self.config.retry_backoff * (2 ** attempt)))


class BrowserFetcher:
    """可选的 Playwright 渲染器：滚动 + 点击「加载更多」+ 收集 XHR。"""

    def __init__(self, config: CrawlConfig, limiter: RateLimiter) -> None:
        self.config = config
        self.limiter = limiter

    @staticmethod
    def available() -> bool:
        try:
            import playwright.sync_api  # noqa: F401
        except Exception:  # noqa: BLE001
            return False
        try:
            from src.services.crawler.renderer import chrome_executable

            return bool(chrome_executable())
        except Exception:  # noqa: BLE001
            return False

    def fetch(self, url: str, *, extra_delay: float = 0.0) -> FetchResult:
        result = FetchResult(url=url, engine="browser")
        if not self.available():
            result.error = "Playwright/Chromium 不可用"
            return result
        self.limiter.wait(url, extra_delay=extra_delay)
        started = time.perf_counter()
        if not _BROWSER_SLOT.acquire(blocking=False):
            result.error = "浏览器实例忙，跳过本次浏览器渲染"
            return result
        async_urls: List[str] = []
        clicks: List[str] = []
        scroll_steps = 0
        try:
            from playwright.sync_api import sync_playwright

            from src.services.crawler.renderer import chrome_executable

            with sync_playwright() as pw:
                browser = pw.chromium.launch(
                    executable_path=chrome_executable(),
                    headless=True,
                    args=[
                        "--no-sandbox",
                        "--disable-dev-shm-usage",
                        "--disable-gpu",
                        "--disable-extensions",
                        "--disable-background-networking",
                        "--renderer-process-limit=3",
                        "--js-flags=--max-old-space-size=256",
                    ],
                )
                try:
                    context = browser.new_context(
                        user_agent=self.config.user_agent,
                        locale="zh-CN",
                        viewport={"width": 1366, "height": 900},
                    )

                    def _route(route) -> None:  # noqa: ANN001 - playwright 回调
                        try:
                            if route.request.resource_type in {"image", "media", "font"}:
                                route.abort()
                            else:
                                route.continue_()
                        except Exception:  # noqa: BLE001
                            pass

                    context.route("**/*", _route)
                    page = context.new_page()

                    def _on_request(request) -> None:  # noqa: ANN001
                        try:
                            if request.resource_type in {"xhr", "fetch"} and len(async_urls) < 20:
                                if request.url not in async_urls:
                                    async_urls.append(request.url)
                        except Exception:  # noqa: BLE001
                            pass

                    page.on("request", _on_request)
                    page.goto(url, wait_until="domcontentloaded", timeout=int(self.config.timeout * 1000))
                    page.wait_for_timeout(1000)
                    for _ in range(max(0, self.config.browser_scroll_steps)):
                        page.mouse.wheel(0, 1400)
                        page.wait_for_timeout(350)
                        scroll_steps += 1
                    if self.config.browser_max_clicks > 0:
                        clicks = self._click_load_more(page)
                    result.text = page.content() or ""
                    result.final_url = page.url
                    result.ok = bool(result.text)
                    result.status_code = 200
                    result.content_type = "text/html; charset=utf-8"
                    result.bytes = len(result.text.encode("utf-8", errors="ignore"))
                    context.close()
                finally:
                    browser.close()
        except Exception as exc:  # noqa: BLE001 - 渲染失败由 Hybrid 回退
            result.error = f"{type(exc).__name__}: {str(exc)[:200]}"
            result.ok = False
            result.elapsed_ms = int((time.perf_counter() - started) * 1000)
            return result
        finally:
            _BROWSER_SLOT.release()
        result.elapsed_ms = int((time.perf_counter() - started) * 1000)
        result.async_urls = async_urls
        result.clicks = clicks
        result.scroll_steps = scroll_steps
        result.blocked = _looks_blocked(200, result.text)
        return result

    def _click_load_more(self, page) -> List[str]:  # noqa: ANN001 - playwright Page
        clicked: List[str] = []
        script = """
        () => {
          const words = ['加载更多','查看更多','展开更多','显示更多','更多内容',
                         'load more','show more','view more','see more'];
          const nodes = Array.from(document.querySelectorAll('button, a, [role="button"], .load-more'));
          for (const el of nodes) {
            const text = (el.innerText || el.textContent || '').trim();
            const href = el.getAttribute('href') || '';
            const lower = text.toLowerCase();
            if (words.some(w => lower.includes(w)) &&
                (href === '' || href === '#' || href.startsWith('javascript'))) {
              el.click();
              return text;
            }
          }
          return null;
        }
        """
        for _ in range(self.config.browser_max_clicks):
            try:
                text = page.evaluate(script)
            except Exception:  # noqa: BLE001 - 点击失败不阻断
                break
            if not text:
                break
            clicked.append(str(text))
            page.wait_for_timeout(700)
        return clicked


class HybridFetcher:
    """按配置选择 HTTP 或浏览器；浏览器失败自动回退 HTTP。"""

    def __init__(self, config: CrawlConfig) -> None:
        self.config = config
        self.limiter = RateLimiter(config.request_interval, config.request_jitter)
        self.http = HttpFetcher(config, self.limiter)
        self.browser = BrowserFetcher(config, self.limiter)
        self.navigation_mode = config.navigation_mode

    def close(self) -> None:
        self.http.close()

    def use_browser(self) -> None:
        self.navigation_mode = "browser"

    def fetch(self, url: str, *, extra_delay: float = 0.0) -> FetchResult:
        if self.navigation_mode == "browser":
            browser_result = self.browser.fetch(url, extra_delay=extra_delay)
            if browser_result.ok:
                return browser_result
            http_result = self.http.fetch(url, extra_delay=extra_delay)
            if http_result.ok:
                http_result.error = browser_result.error or http_result.error
                http_result.engine = "http-fallback"
                return http_result
            if browser_result.error and not http_result.error:
                http_result.error = browser_result.error
            return http_result
        return self.http.fetch(url, extra_delay=extra_delay)

    def fetch_text(self, url: str) -> str:
        return self.http.fetch_text(url)

    def rotate_user_agent(self) -> str:
        return self.http.rotate_user_agent()


def build_fetcher(config: CrawlConfig) -> HybridFetcher:
    return HybridFetcher(config)


def browser_available() -> bool:
    return BrowserFetcher.available()
