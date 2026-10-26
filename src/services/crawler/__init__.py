"""爬虫（页面采集）后端服务。

- ``renderer``      渲染型采集：Playwright/Chromium 优先，纯 HTTP 兜底
- ``live_snapshot`` 多源实时快照（新浪/腾讯），带冲突检测

两个模块都不依赖 FastAPI，方便脚本与单测直接调用。
"""

from .live_snapshot import build_live_snapshot, quote_channel_urls
from .renderer import RenderResult, chrome_executable, render_page, renderer_status

__all__ = [
    "RenderResult",
    "build_live_snapshot",
    "chrome_executable",
    "quote_channel_urls",
    "render_page",
    "renderer_status",
]
