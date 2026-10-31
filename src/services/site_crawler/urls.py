# -*- coding: utf-8 -*-
"""URL 规范化、同站判断、分页识别与资源过滤。

这些函数是爬虫 frontier 去重和「全站覆盖」判断的唯一入口，保持纯函数、
不依赖网络，方便单元测试与离线复算。
"""

from __future__ import annotations

import re
from typing import Iterable, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "utm_id",
    "gclid",
    "fbclid",
    "spm",
    "scm",
    "from_source",
}

# 这些后缀是资源/下载文件，不作为页面遍历；但仍会写入 links.csv 便于审计。
ASSET_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".webp",
    ".bmp",
    ".ico",
    ".svg",
    ".css",
    ".js",
    ".mjs",
    ".map",
    ".json",
    ".xml",
    ".pdf",
    ".zip",
    ".rar",
    ".7z",
    ".gz",
    ".tar",
    ".mp3",
    ".mp4",
    ".avi",
    ".mov",
    ".wmv",
    ".flv",
    ".woff",
    ".woff2",
    ".ttf",
    ".otf",
    ".eot",
    ".exe",
    ".dmg",
    ".apk",
    ".ipa",
}

# 明确不会被当作页面、也不进入 frontier 的协议。
NON_HTTP_SCHEMES = {"mailto", "tel", "sms", "javascript", "data", "file", "ftp"}

_PAGINATION_WORDS = re.compile(
    r"^(下一页|下页|后一页|下一頁|下一頁|next|next page|older|older posts|›|»|>>|→|>)",
    re.IGNORECASE,
)
_LOAD_MORE_WORDS = re.compile(
    r"(加载更多|查看更多|展开更多|显示更多|更多内容|load more|show more|view more|see more)",
    re.IGNORECASE,
)
_PAGE_PARAM_NAMES = ("page", "p", "pg", "pn", "pageno", "page_no", "pageindex", "pageIndex")

_TWO_LEVEL_TLDS = {"co", "com", "org", "net", "gov", "edu", "ac", "mil"}


def normalize_url(url: str, base: Optional[str] = None) -> str:
    """把 URL 归一成可去重的稳定形式。

    - 相对地址基于 ``base`` 解析；
    - 仅保留 http/https；
    - 去掉 fragment 与跟踪参数；
    - 查询参数排序；
    - 非根路径去掉末尾斜杠。
    """
    raw = str(url or "").strip()
    if not raw:
        return ""
    if base:
        raw = urljoin(base, raw)
    try:
        parsed = urlparse(raw)
    except ValueError:
        return ""
    if parsed.scheme.lower() not in {"http", "https"}:
        return ""
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if not host:
        return ""
    port = parsed.port
    default_port = 80 if scheme == "http" else 443
    netloc = host if port in (None, default_port) else f"{host}:{port}"

    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/") or "/"

    query_items = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.lower() not in TRACKING_PARAMS
    ]
    query_items.sort(key=lambda item: (item[0].lower(), item[1]))
    query = urlencode(query_items, doseq=True)
    return urlunparse((scheme, netloc, path, "", query, ""))


def host_of(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def registrable_domain(host: str) -> str:
    """粗略的注册域提取，避免为了爬虫额外引入 PSL 网络依赖。"""
    host = (host or "").lower().strip()
    if not host:
        return ""
    labels = host.split(".")
    if len(labels) <= 2:
        return host
    if labels[-2] in _TWO_LEVEL_TLDS:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def is_same_site(url: str, root_url: str, *, allow_subdomains: bool = True) -> bool:
    host = host_of(url)
    root_host = host_of(root_url)
    if not host or not root_host:
        return False
    if host == root_host:
        return True
    if not allow_subdomains:
        return False
    return registrable_domain(host) == registrable_domain(root_host)


def is_asset_url(url: str) -> bool:
    try:
        path = urlparse(url).path.lower()
    except ValueError:
        return True
    return any(path.endswith(extension) for extension in ASSET_EXTENSIONS)


def is_probably_pagination(anchor_text: str, url: str) -> bool:
    text = re.sub(r"\s+", " ", str(anchor_text or "")).strip()
    if text and _PAGINATION_WORDS.match(text):
        return True
    return page_param_name(url) is not None


def is_load_more_text(text: str) -> bool:
    return bool(_LOAD_MORE_WORDS.search(str(text or "")))


def page_param_name(url: str) -> Optional[str]:
    try:
        items = parse_qsl(urlparse(url).query, keep_blank_values=True)
    except ValueError:
        return None
    for key, _ in items:
        if key in _PAGE_PARAM_NAMES:
            return key
    return None


def next_page_url(url: str, *, max_page: int = 1_000) -> Optional[str]:
    """若 URL 带分页参数则给出下一页候选；否则返回 None。

    仅作为「页面没有可点击的下一页链接」时的兜底，调用方还需要用
    ``max_pagination_pages`` 封顶，避免无限生成页面。
    """
    try:
        parsed = urlparse(url)
        pairs = parse_qsl(parsed.query, keep_blank_values=True)
    except ValueError:
        return None
    changed = False
    result: list[Tuple[str, str]] = []
    for key, value in pairs:
        if key in _PAGE_PARAM_NAMES:
            try:
                number = int(str(value).strip())
            except ValueError:
                number = 1
            number = min(number + 1, max_page)
            result.append((key, str(number)))
            changed = True
        else:
            result.append((key, value))
    if not changed:
        return None
    query = urlencode(result, doseq=True)
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, parsed.params, query, ""))


def filter_urls(urls: Iterable[str], base: Optional[str] = None) -> list[str]:
    """批量规范化并去重，保持首次出现顺序。"""
    seen: set[str] = set()
    ordered: list[str] = []
    for item in urls:
        normalized = normalize_url(item, base)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        ordered.append(normalized)
    return ordered


def origin_of(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}"
