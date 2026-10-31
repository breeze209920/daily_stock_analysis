# -*- coding: utf-8 -*-
"""全站智能爬虫命令行入口。

用法::

    python -m src.services.site_crawler https://example.com \
        --max-pages 100 --max-depth 3 --delay 1.0 \
        --llm auto --out data/crawler_runs
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from typing import Any, List, Optional

from .config import CrawlConfig
from .engine import SiteCrawler
from .fetcher import browser_available

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.services.site_crawler",
        description="全站智能爬虫：自动发现页面、处理分页/动态加载、LLM 结构化导出",
    )
    parser.add_argument("url", nargs="?", help="起始 URL（也可用 --url）")
    parser.add_argument("--url", dest="url_option", help="起始 URL")
    parser.add_argument("--max-pages", type=int, default=None, help="最多抓取页面数（默认 200）")
    parser.add_argument("--max-depth", type=int, default=None, help="最大链接深度（默认 4）")
    parser.add_argument("--delay", type=float, default=None, help="同站请求间隔秒（默认 1.0）")
    parser.add_argument("--jitter", type=float, default=None, help="请求间隔随机抖动秒（默认 0.3）")
    parser.add_argument("--timeout", type=float, default=None, help="单请求超时秒（默认 20）")
    parser.add_argument("--retries", type=int, default=None, help="失败重试次数（默认 3）")
    parser.add_argument("--max-pagination", type=int, default=None, help="单个分页序列最多跟进页数（默认 20）")
    parser.add_argument(
        "--navigation",
        choices=("http", "browser"),
        default=None,
        help="http=纯 HTTP；browser=Playwright 渲染 + 滚动/点击加载更多（需要安装 Playwright）",
    )
    parser.add_argument("--scroll-steps", type=int, default=None, help="浏览器模式滚动步数")
    parser.add_argument("--browser-clicks", type=int, default=None, help="浏览器模式最多点击「加载更多」次数")
    parser.add_argument("--include", action="append", default=None, metavar="REGEX", help="仅抓取匹配 URL 的页面")
    parser.add_argument("--exclude", action="append", default=None, metavar="REGEX", help="排除匹配 URL 的页面")
    parser.add_argument("--no-robots", action="store_true", help="不读取 robots.txt（默认遵守）")
    parser.add_argument("--no-sitemaps", action="store_true", help="不读取 sitemap")
    parser.add_argument("--allow-external", action="store_true", help="允许跨站抓取（默认仅同站）")
    parser.add_argument("--no-subdomains", action="store_true", help="同站判断不包含子域名")
    parser.add_argument("--no-inline-html", action="store_true", help="pages.jsonl 中不内联原始 HTML")
    parser.add_argument(
        "--llm",
        choices=("off", "auto", "full"),
        default=None,
        help="LLM 模式：off=关闭；auto=有模型时启用且受页数上限；full=同样受上限但标记全量处理",
    )
    parser.add_argument("--llm-max-pages", type=int, default=None, help="最多对多少页调用 LLM（默认 30）")
    parser.add_argument("--llm-model", default=None, help="覆盖 LLM 模型名（默认取项目 LITELLM_MODEL）")
    parser.add_argument("--out", default=None, help="输出根目录（默认 data/crawler_runs）")
    parser.add_argument("--print-json", action="store_true", help="把完整运行摘要以 JSON 打印到 stdout")
    parser.add_argument("--verbose", action="store_true", help="输出 debug 日志")
    return parser


def _config_overrides(args: argparse.Namespace) -> dict[str, Any]:
    overrides: dict[str, Any] = {
        "max_pages": args.max_pages,
        "max_depth": args.max_depth,
        "request_interval": args.delay,
        "request_jitter": args.jitter,
        "timeout": args.timeout,
        "max_retries": args.retries,
        "max_pagination_pages": args.max_pagination,
        "navigation_mode": args.navigation,
        "browser_scroll_steps": args.scroll_steps,
        "browser_max_clicks": args.browser_clicks,
        "include_patterns": args.include,
        "exclude_patterns": args.exclude,
        "llm_mode": args.llm,
        "llm_max_pages": args.llm_max_pages,
        "llm_model": args.llm_model,
        "output_dir": args.out,
        "inline_html": False if args.no_inline_html else None,
    }
    if args.no_robots:
        overrides["respect_robots"] = False
    if args.no_sitemaps:
        overrides["follow_sitemaps"] = False
    if args.allow_external:
        overrides["same_site_only"] = False
    if args.no_subdomains:
        overrides["allow_subdomains"] = False
    return overrides


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    url = (args.url_option or args.url or "").strip()
    if not url:
        parser.error("必须提供起始 URL，例如：python -m src.services.site_crawler https://example.com")
    # 复用项目既有 .env 加载入口，确保 DSA_SITE_CRAWLER_* / DSA_CRAWLER_CHROME_PATH 生效。
    try:
        from src.config import setup_env

        setup_env()
    except Exception as exc:  # noqa: BLE001 - 缺少 .env 依赖时按默认值继续运行
        logger.debug("[site-crawler] .env 加载跳过: %s", exc)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        config = CrawlConfig.from_env(url, **_config_overrides(args))
    except ValueError as exc:
        parser.error(str(exc))
        return 2

    if config.navigation_mode == "browser" and not browser_available():
        logger.warning("[site-crawler] 未检测到 Playwright/Chromium，将自动退回 HTTP 抓取")
    if config.llm_mode != "off":
        logger.info("[site-crawler] LLM 模式=%s（不可用时自动退回确定性规则）", config.llm_mode)

    crawler = SiteCrawler(config)
    try:
        summary = crawler.crawl()
    except KeyboardInterrupt:
        logger.warning("[site-crawler] 已中断，已完成页面仍在输出目录中")
        return 130
    except Exception as exc:  # noqa: BLE001 - CLI 需要给出可读错误
        logger.error("[site-crawler] 任务失败: %s", exc)
        return 1

    if args.print_json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        stats = summary.get("stats") or {}
        llm = summary.get("llm") or {}
        print(f"runDir: {summary.get('runDir')}")
        print(
            "pages={pages} failed={failed} skipped={skipped} links={links} depth={depth} "
            "llmCalls={llmCalls} stop={stop}".format(
                pages=stats.get("pages_crawled", 0),
                failed=stats.get("pages_failed", 0),
                skipped=stats.get("pages_skipped", 0),
                links=stats.get("links_discovered", 0),
                depth=stats.get("max_depth_reached", 0),
                llmCalls=llm.get("calls", 0),
                stop=summary.get("stopReason") or "done",
            )
        )
        outputs = (summary.get("manifest") or {}).get("outputs") or {}
        for key in ("pages", "structured", "pagesCsv", "linksCsv", "manifest"):
            if outputs.get(key):
                print(f"{key}: {outputs[key]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
