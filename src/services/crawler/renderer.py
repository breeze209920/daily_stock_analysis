"""渲染型采集器：Playwright(Chromium) 优先，纯 HTTP 兜底。

设计约束（线上 2 核 / 3.5G、可用内存约 1GB）：
- 同一时刻只允许一个浏览器实例（进程内信号量），拿不到就退回 HTTP；
- 可用内存低于阈值直接不启浏览器，避免和 dsa-api 抢内存；
- 浏览器可执行文件优先复用服务器上已存在的 Playwright 缓存（node 侧 e2e 下载的），
  没有再由 ``DSA_CRAWLER_CHROME_PATH`` 指定，最后才尝试 PATH 里的 chrome/chromium。

任何异常都降级为 HTTP 结果，不向上抛，让调用方永远拿到一份可用的 DOM。
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import threading
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import List, Optional

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

RENDER_TIMEOUT_MS = int(os.getenv("DSA_CRAWLER_RENDER_TIMEOUT_MS", "20000") or 20000)
SCROLL_STEPS = int(os.getenv("DSA_CRAWLER_SCROLL_STEPS", "3") or 3)
MIN_FREE_MEM_MB = int(os.getenv("DSA_CRAWLER_RENDER_MIN_FREE_MB", "450") or 450)
HTTP_TIMEOUT_SECONDS = float(os.getenv("DSA_CRAWLER_HTTP_TIMEOUT_SECONDS", "8") or 8)
MAX_ASYNC_URLS = 12
# 行情页里的图片/字体/音视频对 DOM 与 XHR 统计没有价值，拦掉可显著降低内存与耗时
BLOCK_ASSETS = str(os.getenv("DSA_CRAWLER_BLOCK_ASSETS", "1")).strip().lower() not in {"0", "false", "no", "off"}

# auto: 有浏览器就用；playwright: 强制；http: 只用 HTTP；off: 直接复用 HTTP
RENDERER_MODE_ENV = "DSA_CRAWLER_RENDERER"

_KEY_TAGS = {
    "div", "table", "tbody", "tr", "td", "th", "span", "ul", "ol", "li",
    "canvas", "svg", "script", "iframe",
}

_RENDER_SLOT = threading.BoundedSemaphore(1)


@dataclass
class RenderResult:
    """一次页面采集的原始结果 + DOM 统计。"""

    url: str
    ok: bool = False
    rendered: bool = False
    html: str = ""
    node_count: int = 0
    key_node_count: int = 0
    text_node_count: int = 0
    async_request_count: int = 0
    scroll_steps: int = 0
    async_urls: List[str] = field(default_factory=list)
    error: Optional[str] = None

    @property
    def content_length(self) -> int:
        return len(self.html)


class _DomCounter(HTMLParser):
    """轻量 DOM 统计：节点数 / 关键节点数 / 文本节点数。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.node_count = 0
        self.key_node_count = 0
        self.text_node_count = 0

    def handle_starttag(self, tag: str, attrs) -> None:  # noqa: ANN001 - 基类签名
        self.node_count += 1
        if tag in _KEY_TAGS:
            self.key_node_count += 1

    def handle_startendtag(self, tag: str, attrs) -> None:  # noqa: ANN001
        self.node_count += 1
        if tag in _KEY_TAGS:
            self.key_node_count += 1

    def handle_data(self, data: str) -> None:
        if data and data.strip():
            self.text_node_count += 1


def _dom_stats(html: str) -> tuple[int, int, int]:
    if not html:
        return 0, 0, 0
    counter = _DomCounter()
    try:
        counter.feed(html)
        counter.close()
    except Exception:  # noqa: BLE001 - 坏 HTML 不阻断采集
        pass
    return counter.node_count, counter.key_node_count, counter.text_node_count


def _version_key(path: str) -> tuple:
    """按目录名里的数字版本号排序，让 -1248 优先于 -1234。"""
    found = re.findall(r"-(\d+)", path)
    return tuple(int(item) for item in found)


def chrome_executable() -> Optional[str]:
    """定位可用的 Chromium/Chrome 可执行文件。"""
    explicit = (os.getenv("DSA_CRAWLER_CHROME_PATH") or "").strip()
    if explicit and os.path.isfile(explicit):
        return explicit

    candidates: List[str] = []
    for base in (
        os.path.expanduser("~/.cache/ms-playwright"),
        "/root/.cache/ms-playwright",
    ):
        candidates.extend(
            glob.glob(
                os.path.join(
                    base,
                    "chromium_headless_shell-*",
                    "chrome-headless-shell-linux64",
                    "chrome-headless-shell",
                )
            )
        )
        candidates.extend(
            glob.glob(os.path.join(base, "chromium-*", "chrome-linux64", "chrome"))
        )
        candidates.extend(
            glob.glob(os.path.join(base, "chromium-*", "chrome-linux", "chrome"))
        )
    existing = [path for path in candidates if os.path.isfile(path)]
    if existing:
        return sorted(existing, key=_version_key)[-1]

    for name in ("chromium", "chromium-browser", "google-chrome", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _playwright_available() -> bool:
    try:
        import playwright.sync_api  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


def _free_mem_mb() -> Optional[int]:
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except Exception:  # noqa: BLE001 - 非 Linux 环境不做限制
        return None
    return None


def renderer_status() -> dict:
    mode = (os.getenv(RENDERER_MODE_ENV) or "auto").strip().lower()
    chrome = chrome_executable()
    available = bool(chrome) and _playwright_available() and mode not in {"http", "off"}
    return {
        "mode": mode,
        "engine": "playwright" if available else "builtin-http",
        "browserPath": chrome,
        "browserPathConfigured": bool(chrome),
        "modulePathConfigured": _playwright_available(),
        "freeMemMb": _free_mem_mb(),
        "minFreeMemMb": MIN_FREE_MEM_MB,
        "scrollSteps": SCROLL_STEPS,
    }


def _http_fetch(url: str) -> RenderResult:
    result = RenderResult(url=url)
    try:
        import httpx

        response = httpx.get(
            url,
            timeout=HTTP_TIMEOUT_SECONDS,
            follow_redirects=True,
            headers={"User-Agent": DEFAULT_UA, "Accept-Language": "zh-CN,zh;q=0.9"},
        )
        result.html = response.text or ""
        result.ok = response.status_code < 400 and bool(result.html)
        if not result.ok:
            result.error = f"HTTP {response.status_code}"
    except Exception as exc:  # noqa: BLE001 - 采集失败降级为空结果
        result.error = str(exc)[:200]
    result.node_count, result.key_node_count, result.text_node_count = _dom_stats(result.html)
    return result


def _render_with_playwright(url: str, chrome: str) -> RenderResult:
    from playwright.sync_api import sync_playwright

    result = RenderResult(url=url)
    async_urls: List[str] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=chrome,
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--disable-extensions",
                "--disable-background-networking",
                "--renderer-process-limit=3",
                "--disable-features=Translate,BackForwardCache,AcceptCHFrame,MediaRouter,OptimizationHints",
                "--js-flags=--max-old-space-size=192",
            ],
        )
        try:
            context = browser.new_context(
                user_agent=DEFAULT_UA,
                locale="zh-CN",
                viewport={"width": 1366, "height": 900},
            )
            if BLOCK_ASSETS:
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

            def _on_request(request) -> None:  # noqa: ANN001 - playwright 回调
                try:
                    if request.resource_type in {"xhr", "fetch"} and len(async_urls) < MAX_ASYNC_URLS:
                        if request.url not in async_urls:
                            async_urls.append(request.url)
                except Exception:  # noqa: BLE001
                    pass

            page.on("request", _on_request)
            page.goto(url, wait_until="domcontentloaded", timeout=RENDER_TIMEOUT_MS)
            page.wait_for_timeout(1200)
            steps = 0
            for _ in range(max(0, SCROLL_STEPS)):
                page.mouse.wheel(0, 1400)
                page.wait_for_timeout(350)
                steps += 1
            result.html = page.content() or ""
            result.rendered = True
            result.ok = bool(result.html)
            result.scroll_steps = steps
            context.close()
        finally:
            browser.close()

    result.async_urls = async_urls
    result.async_request_count = len(async_urls)
    result.node_count, result.key_node_count, result.text_node_count = _dom_stats(result.html)
    return result


def render_page(url: str, *, allow_browser: bool = True) -> RenderResult:
    """采集一个页面：优先浏览器渲染，任何不可用/失败都退回 HTTP。

    ``allow_browser=False`` 时只走 HTTP。中控台每次切换个股都会自动订阅一次采集，
    在 2 核机器上启一次 Chromium 要占满一个核约 20s（会拖慢整页），
    自动链路因此只做 HTTP；显式 ``/run``（深度采集）仍然可以用浏览器。
    """
    mode = (os.getenv(RENDERER_MODE_ENV) or "auto").strip().lower()
    if mode == "off" or not url:
        return _http_fetch(url) if url else RenderResult(url=url, error="empty url")
    if not allow_browser:
        return _http_fetch(url)

    chrome = chrome_executable() if mode in {"auto", "playwright"} else None
    if not chrome or not _playwright_available():
        return _http_fetch(url)

    free_mem = _free_mem_mb()
    if free_mem is not None and free_mem < MIN_FREE_MEM_MB:
        fallback = _http_fetch(url)
        fallback.error = f"内存不足({free_mem}MB<{MIN_FREE_MEM_MB}MB)，已退回 HTTP"
        return fallback

    if not _RENDER_SLOT.acquire(blocking=False):
        # 浏览器已被占用时立刻返回，不再串一次 8s 的 HTTP 兜底：
        # 采集是「增强项」，为它排队占线程会把整个 API 的线程池拖满（2 核机器上尤其明显）。
        return RenderResult(url=url, error="浏览器实例忙，跳过本次采集")
    try:
        return _render_with_playwright(url, chrome)
    except Exception as exc:  # noqa: BLE001 - 渲染失败必须降级
        fallback = _http_fetch(url)
        fallback.error = f"渲染失败: {str(exc)[:180]}"
        return fallback
    finally:
        _RENDER_SLOT.release()
