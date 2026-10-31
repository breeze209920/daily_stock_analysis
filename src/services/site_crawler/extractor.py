# -*- coding: utf-8 -*-
"""页面解析：正文、标题、表格、链接、分页与动态加载信号。

解析全部基于 BeautifulSoup + lxml，不联网、不执行 JS。浏览器渲染后的 HTML 同样
走这里，因此 HTTP 与浏览器两条路径的抽取结果结构保持一致。
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from .models import ExtractedPage, PageLink
from .urls import (
    filter_urls,
    is_asset_url,
    is_load_more_text,
    is_probably_pagination,
    is_same_site,
    normalize_url,
)

_REMOVABLE_TAGS = ("script", "style", "noscript", "template", "svg", "canvas", "iframe")
_WS_RE = re.compile(r"[ \t\r\f\v]+")
_BLANK_LINES_RE = re.compile(r"\n{3,}")
_ASYNC_HINT_RE = re.compile(
    r"['\"`]((?:https?:)?/[^'\"`\s]{2,200}/(?:api|ajax|json|list|page)[^'\"`\s]{0,120})['\"`]",
    re.IGNORECASE,
)


def _normalize_text(value: str) -> str:
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    text = _WS_RE.sub(" ", text)
    lines = [line.strip() for line in text.split("\n")]
    text = "\n".join(line for line in lines if line)
    return _BLANK_LINES_RE.sub("\n\n", text).strip()


def _text_of(node: Optional[Tag]) -> str:
    if node is None:
        return ""
    return _normalize_text(node.get_text(" ", strip=True))


class PageExtractor:
    def __init__(self, *, allow_subdomains: bool = True) -> None:
        self.allow_subdomains = allow_subdomains

    def extract(self, url: str, html: str, *, final_url: Optional[str] = None) -> ExtractedPage:
        base_url = final_url or url
        page = ExtractedPage(url=url)
        if not html:
            return page
        try:
            soup = BeautifulSoup(html, "lxml")
        except Exception:  # noqa: BLE001 - 坏 HTML 退回标准库解析器
            soup = BeautifulSoup(html, "html.parser")

        page.meta = self._extract_meta(soup, base_url)
        page.language = str(soup.html.get("lang") or "") if soup.html else ""
        page.title = (
            str(page.meta.get("og:title") or "").strip()
            or _text_of(soup.title)
            or self._first_heading(soup)
        )
        page.json_ld = self._extract_json_ld(soup)
        script_text = " ".join(node.get_text() or "" for node in soup.find_all("script")[:30])

        for tag in soup.find_all(_REMOVABLE_TAGS):
            tag.decompose()

        body = soup.body or soup
        full_text = _normalize_text(body.get_text("\n", strip=True))
        main_node = self._choose_main_node(body)
        main_text = _text_of(main_node)
        if not main_text:
            main_text = full_text

        page.text = full_text
        page.main_text = main_text
        page.word_count = len(re.sub(r"\s+", "", main_text))
        page.headings = self._extract_headings(soup)
        page.paragraphs = [
            _text_of(node) for node in soup.find_all("p") if _text_of(node)
        ][:500]
        page.tables = self._extract_tables(soup)

        links, pagination_links, images, dynamic_hints = self._extract_links(
            soup, base_url, url, script_text=script_text
        )
        page.links = links
        page.pagination_links = pagination_links
        page.images = images
        page.dynamic_hints = dynamic_hints
        page.priority = self._score_priority(page, main_node)
        return page

    def _extract_meta(self, soup: BeautifulSoup, base_url: str) -> Dict[str, Any]:
        meta: Dict[str, Any] = {}
        for node in soup.find_all("meta"):
            key = node.get("property") or node.get("name") or node.get("http-equiv")
            content = node.get("content")
            if key and content:
                meta[str(key).strip().lower()] = _normalize_text(str(content))[:500]
        canonical = soup.find("link", attrs={"rel": "canonical"})
        if canonical and canonical.get("href"):
            meta["canonical"] = urljoin(base_url, str(canonical.get("href")))
        return meta

    def _first_heading(self, soup: BeautifulSoup) -> str:
        node = soup.find("h1")
        return _text_of(node)

    def _choose_main_node(self, body: Tag) -> Tag:
        for selector in ("main", "article", "[role=main]"):
            node = body.select_one(selector)
            if node is not None:
                return node
        best_node: Optional[Tag] = None
        best_score = -1.0
        for node in body.find_all(["div", "section"], limit=600):
            text_len = len(node.get_text(" ", strip=True))
            if text_len < 80:
                continue
            score = text_len + 60 * len(node.find_all("p")) - 15 * len(node.find_all("a"))
            if score > best_score:
                best_node = node
                best_score = score
        return best_node or body

    def _extract_headings(self, soup: BeautifulSoup) -> List[Dict[str, Any]]:
        headings: List[Dict[str, Any]] = []
        for level in range(1, 5):
            for node in soup.find_all(f"h{level}"):
                text = _text_of(node)
                if text:
                    headings.append({"level": level, "text": text[:500]})
            if len(headings) >= 80:
                break
        return headings[:80]

    def _extract_tables(self, soup: BeautifulSoup) -> List[List[Dict[str, Any]]]:
        tables: List[List[Dict[str, Any]]] = []
        for table in soup.find_all("table")[:10]:
            rows = table.find_all("tr")[:100]
            if not rows:
                continue
            headers: List[str] = []
            data_rows: List[Tag] = rows
            first_cells = rows[0].find_all(["th", "td"])
            if first_cells and all(cell.name == "th" for cell in first_cells):
                headers = [_text_of(cell) or f"col{index + 1}" for index, cell in enumerate(first_cells)]
                data_rows = rows[1:]
            parsed: List[Dict[str, Any]] = []
            for row in data_rows:
                cells = row.find_all(["td", "th"])
                if not cells:
                    continue
                if not headers:
                    headers = [f"col{index + 1}" for index in range(len(cells))]
                values = [_text_of(cell) for cell in cells]
                parsed.append(
                    {
                        headers[index] if index < len(headers) else f"col{index + 1}": value
                        for index, value in enumerate(values)
                    }
                )
            if parsed:
                tables.append(parsed)
        return tables

    def _extract_json_ld(self, soup: BeautifulSoup) -> List[Any]:
        items: List[Any] = []
        for node in soup.find_all("script", attrs={"type": "application/ld+json"})[:10]:
            raw = node.string or node.get_text()
            if not raw:
                continue
            try:
                items.append(json.loads(raw))
            except (TypeError, ValueError):
                continue
        return items

    def _extract_links(
        self,
        soup: BeautifulSoup,
        base_url: str,
        root_url: str,
        *,
        script_text: str = "",
    ) -> tuple[List[PageLink], List[str], List[Dict[str, str]], Dict[str, Any]]:
        links: List[PageLink] = []
        pagination: List[str] = []
        images: List[Dict[str, str]] = []
        dynamic_urls: List[str] = []
        click_targets: List[Dict[str, str]] = []
        seen: set[tuple[str, str, str]] = set()

        for node in soup.find_all("a"):
            raw_href = str(node.get("href") or "").strip()
            anchor = _text_of(node)[:300]
            rel = " ".join(node.get("rel") or []) if isinstance(node.get("rel"), (list, tuple)) else str(node.get("rel") or "")
            if not raw_href or raw_href.startswith(("#", "javascript:", "mailto:", "tel:")):
                if anchor:
                    click_targets.append({"text": anchor, "href": raw_href, "tag": "a"})
                continue
            resolved = normalize_url(urljoin(base_url, raw_href))
            if not resolved:
                continue
            if is_asset_url(resolved):
                kind = "asset"
            elif not is_same_site(resolved, root_url, allow_subdomains=self.allow_subdomains):
                kind = "external"
            elif "next" in rel.lower() or is_probably_pagination(anchor, resolved):
                kind = "pagination"
                pagination.append(resolved)
            else:
                kind = "internal"
            key = (resolved, anchor[:120], kind)
            if key in seen:
                continue
            seen.add(key)
            links.append(PageLink(url=resolved, anchor=anchor, kind=kind, rel=rel, source="a"))

        for node in soup.find_all(["link", "area"]):
            rel = node.get("rel") or []
            rel_text = " ".join(rel) if isinstance(rel, (list, tuple)) else str(rel)
            if "next" in rel_text.lower():
                href = str(node.get("href") or "").strip()
                resolved = normalize_url(urljoin(base_url, href))
                if resolved:
                    pagination.append(resolved)
                    links.append(PageLink(url=resolved, anchor="", kind="pagination", rel=rel_text, source=node.name))

        for node in soup.find_all(True):
            for attribute in ("data-url", "data-href", "data-link", "data-page-url"):
                raw = str(node.get(attribute) or "").strip()
                if not raw or raw.startswith(("#", "javascript:")):
                    continue
                resolved = normalize_url(urljoin(base_url, raw))
                if not resolved:
                    continue
                dynamic_urls.append(resolved)
                click_targets.append({"text": attribute, "href": resolved, "tag": node.name})

        for node in soup.select("button, [role=button]"):
            text = _text_of(node)[:300]
            if text and is_load_more_text(text):
                click_targets.append({"text": text, "href": str(node.get("data-url") or ""), "tag": node.name})

        for node in soup.find_all("img")[:200]:
            raw_src = str(node.get("src") or node.get("data-src") or "").strip()
            if not raw_src:
                continue
            images.append(
                {
                    "src": normalize_url(urljoin(base_url, raw_src)),
                    "alt": str(node.get("alt") or "")[:200],
                }
            )

        async_hints = filter_urls(
            [urljoin(base_url, match.group(1)) for match in _ASYNC_HINT_RE.finditer(script_text)],
            base_url,
        )[:20]

        dynamic_hints = {
            "loadMoreButtons": [
                item["text"] for item in click_targets if item.get("text") and is_load_more_text(item["text"])
            ][:20],
            "clickTargets": click_targets[:50],
            "dataUrls": filter_urls(dynamic_urls, base_url)[:50],
            "asyncEndpointHints": async_hints,
            "hasInfiniteScroll": bool(
                re.search(r"(infinite[-_ ]?scroll|load[-_ ]?more|加载更多)", script_text, re.IGNORECASE)
            ),
        }
        return links, filter_urls(pagination, base_url), images, dynamic_hints

    def _score_priority(self, page: ExtractedPage, main_node: Tag) -> Dict[str, Any]:
        text_len = len(page.main_text)
        link_count = len(page.links)
        page_type = "unknown"
        if link_count >= 30 and text_len < 2500:
            page_type = "listing"
        elif text_len >= 500 or (
            main_node.name in {"main", "article"} and text_len >= 50
        ):
            page_type = "detail"

        score = 0
        signals: List[str] = []
        if main_node.name in {"main", "article"} or main_node.get("role") == "main":
            score += 2
            signals.append(f"semantic-{main_node.name}")
        if text_len >= 300:
            score += 2
            signals.append("text>=300")
        if text_len >= 1500:
            score += 2
            signals.append("text>=1500")
        if page.headings:
            score += 1
            signals.append("headings")
        if page.tables:
            score += 1
            signals.append("tables")
        if page.json_ld:
            score += 1
            signals.append("json-ld")
        if link_count >= 30 and text_len < 1000:
            score -= 2
            signals.append("link-dense")
        if text_len < 100:
            score -= 1
            signals.append("thin-text")

        level = "high" if score >= 5 else ("medium" if score >= 3 else "low")
        return {
            "score": score,
            "level": level,
            "page_type": page_type,
            "signals": signals,
            "textLength": text_len,
            "linkCount": link_count,
            "headingCount": len(page.headings),
            "tableCount": len(page.tables),
        }


def apply_rules(html: str, rules: Any) -> Dict[str, Any]:
    """执行 LLM 生成的 CSS 选择器规则。

    支持的规则形态::

        {"version": 1, "fields": [
            {"name": "title", "selector": "h1", "type": "text"},
            {"name": "body", "selector": "article", "type": "text"},
            {"name": "tags", "selector": ".tag", "type": "text", "multiple": true},
            {"name": "items", "selector": ".item", "type": "list",
             "fields": [{"name": "name", "selector": ".name", "type": "text"}]}
        ]}
    """
    if not isinstance(rules, dict):
        return {}
    fields = rules.get("fields")
    if not isinstance(fields, list):
        return {}
    if not html:
        return {}
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:  # noqa: BLE001
        soup = BeautifulSoup(html, "html.parser")

    output: Dict[str, Any] = {}
    for field in fields[:40]:
        if not isinstance(field, dict):
            continue
        name = str(field.get("name") or "").strip()
        selector = str(field.get("selector") or "").strip()
        if not name or not selector:
            continue
        try:
            output[name] = _extract_field(soup, field)
        except Exception:  # noqa: BLE001 - 单字段选择器异常不影响其它字段
            output[name] = None
    return output


def _extract_field(container: Any, field: Dict[str, Any]) -> Any:
    selector = str(field.get("selector") or "")
    field_type = str(field.get("type") or "text").lower()
    multiple = bool(field.get("multiple")) or field_type == "list"
    nodes = container.select(selector)[:500]
    if not nodes:
        return [] if multiple else None
    if field_type == "list":
        subfields = field.get("fields") or []
        if isinstance(subfields, list) and subfields:
            return [
                {
                    str(sub.get("name")): _extract_field(node, sub)
                    for sub in subfields[:20]
                    if isinstance(sub, dict) and sub.get("name") and sub.get("selector")
                }
                for node in nodes
            ]
        return [_node_value(node, "text", None) for node in nodes]
    if multiple:
        return [_node_value(node, field_type, field.get("attribute")) for node in nodes]
    return _node_value(nodes[0], field_type, field.get("attribute"))


def _node_value(node: Tag, field_type: str, attribute: Any) -> Any:
    if field_type == "html":
        return str(node)
    if field_type == "attr":
        attr = str(attribute or "").strip()
        return node.get(attr) if attr else None
    if field_type == "href":
        return node.get("href")
    if field_type == "src":
        return node.get("src")
    return _normalize_text(node.get_text(" ", strip=True))


def build_extractor(*, allow_subdomains: bool = True) -> PageExtractor:
    return PageExtractor(allow_subdomains=allow_subdomains)
