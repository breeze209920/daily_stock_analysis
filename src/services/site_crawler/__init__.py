# -*- coding: utf-8 -*-
"""全站智能爬虫包。

对外入口：
- ``CrawlConfig`` / ``SiteCrawler``：脚本与 API 可编程调用；
- ``python -m src.services.site_crawler``：CLI。
"""

from .config import CrawlConfig, build_config
from .engine import SiteCrawler
from .models import CrawlPage, CrawlStats, ExtractedPage, PageLink, now_iso
from .urls import is_same_site, normalize_url

__all__ = [
    "CrawlConfig",
    "CrawlPage",
    "CrawlStats",
    "ExtractedPage",
    "PageLink",
    "SiteCrawler",
    "build_config",
    "is_same_site",
    "normalize_url",
    "now_iso",
]
