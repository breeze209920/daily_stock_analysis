# -*- coding: utf-8 -*-
"""LLM 辅助层：页面结构分析、内容优先级、抽取规则、反爬建议与清洗结构化。

LLM 是增强能力，不是前置依赖：
- 未配置模型 / 调用失败 / 超过页面上限时，自动退回确定性规则；
- 所有 LLM 输出都会做结构校验与长度裁剪，坏 JSON 不会污染导出数据；
- 反爬建议只允许白名单动作（slow_down / rotate_user_agent / use_browser / stop）。
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from .models import ExtractedPage

logger = logging.getLogger(__name__)

_PRIORITY_VALUES = {"high", "medium", "low"}
_PAGE_TYPES = {"detail", "listing", "search", "profile", "other"}
_ANTI_CRAWL_ACTIONS = {"slow_down", "rotate_user_agent", "use_browser", "stop", "continue"}

SYSTEM_PROMPT = (
    "You are a careful web crawling analyst. "
    "Return ONLY one valid JSON object, no markdown, no code fences, no explanation. "
    "Never invent content that is not present in the supplied page material."
)

PROCESS_PROMPT = """Analyze this crawled web page and return JSON for a crawler pipeline.

URL: {url}
Final URL: {final_url}
Title: {title}
Language: {language}
Meta: {meta}
Page structure summary: {structure}
Headings: {headings}
Paragraph samples: {paragraphs}
Tables (first rows): {tables}
Link summary: {links}
Pagination hints: {pagination}
Dynamic loading hints: {dynamic}
Deterministic heuristic priority: {priority}

Return exactly this JSON shape:
{{
  "pageType": "detail|listing|search|profile|other",
  "priority": "high|medium|low",
  "priorityReasons": ["short reason"],
  "mainContentSelector": "CSS selector for the main content or empty string",
  "extractionRules": {{
    "version": 1,
    "fields": [
      {{"name": "title", "selector": "h1", "type": "text"}},
      {{"name": "content", "selector": "article", "type": "text"}}
    ]
  }},
  "paginated": true,
  "dynamicLoading": true,
  "antiCrawl": {{
    "risk": "low|medium|high",
    "signals": ["what looks like anti-crawl protection"],
    "suggestions": ["compliant coping suggestion"]
  }},
  "structured": {{
    "summary": "2-4 sentence summary of the page",
    "keyPoints": ["important fact"],
    "sections": [{{"heading": "section heading", "content": "section text"}}],
    "entities": [{{"type": "organization|person|product|place|other", "name": "entity name"}}],
    "keywords": ["keyword"]
  }}
}}

Rules:
- extractionRules selectors must be valid CSS selectors that exist in this page.
- Use empty strings or empty arrays when information is unavailable.
- Do not include HTML in your answer.
"""

BLOCK_PROMPT = """A crawler request was blocked or rate limited. Suggest a compliant next action.

URL: {url}
HTTP status: {status}
Response headers: {headers}
Response snippet: {snippet}

Return JSON only:
{{"action": "slow_down|rotate_user_agent|use_browser|stop|continue",
  "delayMultiplier": 1.5,
  "reason": "short reason"}}
"""


class LLMAdvisor:
    def __init__(
        self,
        *,
        mode: str = "auto",
        model: str = "",
        max_pages: int = 30,
        timeout: float = 60.0,
    ) -> None:
        self.mode = str(mode or "auto").strip().lower()
        self.model = str(model or "").strip()
        self.max_pages = max(0, int(max_pages))
        self.timeout = max(1.0, float(timeout))
        self.calls = 0
        self.failures = 0
        self.fallbacks = 0
        self._backend_checked = False
        self._backend: Optional[Tuple[Any, str, Dict[str, Any]]] = None

    @property
    def enabled(self) -> bool:
        return self.mode != "off"

    @property
    def available(self) -> bool:
        return self.enabled and self._resolve_backend() is not None

    @property
    def stats(self) -> Dict[str, Any]:
        return {
            "mode": self.mode,
            "available": self.available,
            "model": self._backend[1] if self._backend else self.model,
            "calls": self.calls,
            "failures": self.failures,
            "fallbacks": self.fallbacks,
            "maxPages": self.max_pages,
        }

    def process_page(
        self,
        page: ExtractedPage,
        html: str,
        *,
        final_url: str = "",
        page_index: int = 0,
    ) -> Dict[str, Any]:
        if not self.enabled:
            return self._fallback_process(page, source="disabled")
        if self.calls >= self.max_pages:
            self.fallbacks += 1
            return self._fallback_process(page, source="limit")
        backend = self._resolve_backend()
        if backend is None:
            self.fallbacks += 1
            return self._fallback_process(page, source="unavailable")

        prompt = PROCESS_PROMPT.format(
            url=page.url,
            final_url=final_url or page.url,
            title=page.title[:200],
            language=page.language,
            meta=json.dumps(page.meta, ensure_ascii=False)[:1500],
            structure=json.dumps(summarize_structure(html), ensure_ascii=False)[:2000],
            headings=json.dumps(page.headings[:20], ensure_ascii=False)[:1500],
            paragraphs=json.dumps(page.paragraphs[:8], ensure_ascii=False)[:3000],
            tables=json.dumps(page.tables[:2], ensure_ascii=False)[:1500],
            links=json.dumps(
                [{"url": link.url, "text": link.anchor[:80], "kind": link.kind} for link in page.links[:30]],
                ensure_ascii=False,
            )[:2000],
            pagination=json.dumps(page.pagination_links[:10], ensure_ascii=False),
            dynamic=json.dumps(page.dynamic_hints, ensure_ascii=False)[:1500],
            priority=json.dumps(page.priority, ensure_ascii=False),
        )
        parsed = self._call_json(prompt, max_tokens=2200)
        if parsed is None:
            self.fallbacks += 1
            return self._fallback_process(page, source="llm-error")
        return self._normalize_process(parsed, page, source="llm")

    def advise_blocked(
        self,
        *,
        url: str,
        status: Optional[int],
        headers: Dict[str, str],
        snippet: str,
    ) -> Dict[str, Any]:
        fallback = {
            "action": "slow_down" if status in {429, 503} else "continue",
            "delayMultiplier": 1.5 if status in {429, 503} else 1.0,
            "reason": f"HTTP {status}",
            "source": "fallback",
        }
        if not self.available or self.calls >= self.max_pages:
            return fallback
        prompt = BLOCK_PROMPT.format(
            url=url,
            status=status,
            headers=json.dumps({key: value for key, value in headers.items() if key.lower() != "set-cookie"})[:1000],
            snippet=(snippet or "")[:600],
        )
        parsed = self._call_json(prompt, max_tokens=400)
        if parsed is None:
            return fallback
        action = str(parsed.get("action") or "").strip().lower()
        if action not in _ANTI_CRAWL_ACTIONS:
            action = fallback["action"]
        try:
            multiplier = float(parsed.get("delayMultiplier") or fallback["delayMultiplier"])
        except (TypeError, ValueError):
            multiplier = fallback["delayMultiplier"]
        return {
            "action": action,
            "delayMultiplier": min(10.0, max(1.0, multiplier)),
            "reason": str(parsed.get("reason") or "")[:300],
            "source": "llm",
        }

    # ── 后端调用 ──────────────────────────────────────────────────────────

    def _resolve_backend(self) -> Optional[Tuple[Any, str, Dict[str, Any]]]:
        if self._backend_checked:
            return self._backend
        self._backend_checked = True
        if not self.enabled:
            return None
        try:
            import litellm

            from src.config import extra_litellm_params, get_api_keys_for_model, get_config

            config = get_config()
            model = self.model or str(getattr(config, "litellm_model", "") or "").strip()
            if not model:
                return None
            kwargs: Dict[str, Any] = {"model": model}
            try:
                keys = get_api_keys_for_model(model, config)
            except Exception:  # noqa: BLE001 - 老配置可能没有该 helper
                keys = []
            if keys:
                kwargs["api_key"] = keys[0]
            else:
                # legacy helper 只读通用 provider key；通道级 key 在 LLM_<PROVIDER>_API_KEY(S) 下。
                channel_key = _channel_api_key(model)
                if channel_key:
                    kwargs["api_key"] = channel_key
            try:
                kwargs.update(extra_litellm_params(model, config))
            except Exception:  # noqa: BLE001
                pass
            self._backend = (litellm, model, kwargs)
        except Exception as exc:  # noqa: BLE001 - 没有 LLM 环境时关闭增强即可
            logger.debug("[site-crawler] LLM 不可用: %s", exc)
            self._backend = None
        return self._backend

    def _call_json(self, prompt: str, *, max_tokens: int) -> Optional[Dict[str, Any]]:
        backend = self._resolve_backend()
        if backend is None:
            return None
        litellm, model, base_kwargs = backend
        self.calls += 1
        try:
            response = litellm.completion(
                **base_kwargs,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.1,
                max_tokens=max_tokens,
                timeout=self.timeout,
            )
            content = response.choices[0].message.content
            parsed = parse_json_object(str(content or ""))
            if parsed is None:
                raise ValueError("LLM 未返回可解析的 JSON")
            return parsed
        except Exception as exc:  # noqa: BLE001 - 降级而不是中断整站任务
            self.failures += 1
            logger.warning("[site-crawler] LLM 调用失败(%s): %s", model, str(exc)[:200])
            return None

    # ── 结果归一化 ────────────────────────────────────────────────────────

    def _normalize_process(self, data: Dict[str, Any], page: ExtractedPage, *, source: str) -> Dict[str, Any]:
        page_type = str(data.get("pageType") or "").lower()
        if page_type not in _PAGE_TYPES:
            page_type = str(page.priority.get("page_type") or "unknown")
        priority = str(data.get("priority") or "").lower()
        if priority not in _PRIORITY_VALUES:
            priority = str(page.priority.get("level") or "medium")

        rules = data.get("extractionRules")
        if not isinstance(rules, dict):
            rules = {}
        rules = _sanitize_rules(rules)

        structured = data.get("structured")
        if not isinstance(structured, dict):
            structured = {}
        structured = self._normalize_structured(structured, page)

        anti_crawl = data.get("antiCrawl")
        if not isinstance(anti_crawl, dict):
            anti_crawl = {}
        reasons = data.get("priorityReasons")
        return {
            "source": source,
            "pageType": page_type,
            "priority": priority,
            "priorityReasons": _string_list(reasons, 10, 200),
            "mainContentSelector": str(data.get("mainContentSelector") or "")[:200],
            "extractionRules": rules,
            "paginated": bool(data.get("paginated", bool(page.pagination_links))),
            "dynamicLoading": bool(data.get("dynamicLoading", bool(page.dynamic_hints.get("loadMoreButtons")))),
            "antiCrawl": {
                "risk": str(anti_crawl.get("risk") or "unknown")[:20],
                "signals": _string_list(anti_crawl.get("signals"), 10, 200),
                "suggestions": _string_list(anti_crawl.get("suggestions"), 10, 300),
            },
            "structured": structured,
            "model": self._backend[1] if self._backend else self.model,
            "error": None,
        }

    def _fallback_process(self, page: ExtractedPage, *, source: str) -> Dict[str, Any]:
        return {
            "source": source,
            "pageType": str(page.priority.get("page_type") or "unknown"),
            "priority": str(page.priority.get("level") or "medium"),
            "priorityReasons": [str(item) for item in page.priority.get("signals") or []][:10],
            "mainContentSelector": "",
            "extractionRules": {},
            "paginated": bool(page.pagination_links),
            "dynamicLoading": bool(page.dynamic_hints.get("loadMoreButtons")),
            "antiCrawl": {"risk": "unknown", "signals": [], "suggestions": []},
            "structured": self._normalize_structured({}, page),
            "model": None,
            "error": None if source == "disabled" else source,
        }

    def _normalize_structured(self, structured: Dict[str, Any], page: ExtractedPage) -> Dict[str, Any]:
        summary = str(structured.get("summary") or "").strip()
        if not summary:
            summary = page.main_text[:600]
        key_points = _string_list(structured.get("keyPoints"), 20, 400)
        if not key_points:
            key_points = [item[:400] for item in page.paragraphs[:5] if item]
        sections = structured.get("sections")
        normalized_sections: List[Dict[str, str]] = []
        if isinstance(sections, list):
            for item in sections[:30]:
                if not isinstance(item, dict):
                    continue
                heading = str(item.get("heading") or "").strip()[:300]
                content = str(item.get("content") or "").strip()[:3000]
                if heading or content:
                    normalized_sections.append({"heading": heading, "content": content})
        if not normalized_sections:
            normalized_sections = [
                {"heading": f"Part {index + 1}", "content": item[:2000]}
                for index, item in enumerate(page.paragraphs[:10])
                if item
            ]
        entities = structured.get("entities")
        normalized_entities: List[Dict[str, str]] = []
        if isinstance(entities, list):
            for item in entities[:30]:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "").strip()[:300]
                if name:
                    normalized_entities.append(
                        {"type": str(item.get("type") or "other")[:40], "name": name}
                    )
        keywords = _string_list(structured.get("keywords"), 30, 100)
        if not keywords:
            raw_keywords = str(page.meta.get("keywords") or "")
            keywords = [item.strip()[:100] for item in re.split(r"[,，;；]", raw_keywords) if item.strip()][:20]
        return {
            "summary": summary[:2000],
            "keyPoints": key_points,
            "sections": normalized_sections,
            "entities": normalized_entities,
            "keywords": keywords,
            "body": page.main_text,
        }


def summarize_structure(html: str) -> Dict[str, Any]:
    """给 LLM 的轻量结构摘要，避免把整页 HTML 塞进 prompt。"""
    if not html:
        return {}
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "lxml")
    except Exception:  # noqa: BLE001
        return {}
    if soup.body is None:
        return {}
    counts = {
        tag: len(soup.body.find_all(tag, limit=400))
        for tag in ("article", "main", "section", "div", "table", "ul", "li", "p", "a", "form")
    }
    class_counts: Dict[str, int] = {}
    for node in soup.body.find_all(True, limit=800):
        for class_name in node.get("class") or []:
            name = str(class_name)[:60]
            if name:
                class_counts[name] = class_counts.get(name, 0) + 1
    top_classes = sorted(class_counts.items(), key=lambda item: item[1], reverse=True)[:15]
    return {
        "tagCounts": counts,
        "topClasses": [{"class": name, "count": count} for name, count in top_classes],
        "hasMain": bool(soup.body.find("main")),
        "hasArticle": bool(soup.body.find("article")),
        "hasTable": bool(soup.body.find("table")),
    }


def _channel_api_key(model: str) -> str:
    """按 ``LLM_<PROVIDER>_API_KEY(S)`` 读取通道级 key，兼容通用 ``<PROVIDER>_API_KEY(S)``。"""
    provider = str(model or "").split("/", 1)[0].strip().lower()
    if not provider:
        return ""
    upper = provider.upper().replace("-", "_")
    for name in (
        f"LLM_{upper}_API_KEYS",
        f"LLM_{upper}_API_KEY",
        f"{upper}_API_KEYS",
        f"{upper}_API_KEY",
    ):
        raw = os.getenv(name) or ""
        for item in raw.split(","):
            item = item.strip()
            if item:
                return item
    return ""


def parse_json_object(text: str) -> Optional[Dict[str, Any]]:
    """从可能带 markdown/code fence 的 LLM 文本中提取 JSON 对象。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\s*```$", "", raw)
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        return None
    candidate = raw[start : end + 1]
    for parser in (json.loads, _json_repair_loads):
        try:
            value = parser(candidate)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(value, dict):
            return value
    return None


def _json_repair_loads(text: str) -> Any:
    import json_repair

    return json_repair.loads(text)


def _string_list(value: Any, limit: int, max_length: int) -> List[str]:
    if not isinstance(value, list):
        return []
    items: List[str] = []
    for item in value[:limit]:
        text = str(item or "").strip()
        if text:
            items.append(text[:max_length])
    return items


_FIELD_TYPES = {"text", "html", "attr", "list", "href", "src"}


def _sanitize_rules(rules: Dict[str, Any]) -> Dict[str, Any]:
    fields = rules.get("fields")
    if not isinstance(fields, list):
        return {}
    sanitized: List[Dict[str, Any]] = []
    for item in fields[:40]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        selector = str(item.get("selector") or "").strip()
        if not name or not selector:
            continue
        field_type = str(item.get("type") or "text").lower()
        if field_type not in _FIELD_TYPES:
            field_type = "text"
        field: Dict[str, Any] = {
            "name": name[:60],
            "selector": selector[:300],
            "type": field_type,
        }
        if item.get("multiple"):
            field["multiple"] = True
        if item.get("attribute"):
            field["attribute"] = str(item.get("attribute"))[:60]
        if field_type == "list":
            subfields = item.get("fields")
            if isinstance(subfields, list):
                field["fields"] = _sanitize_rules({"fields": subfields}).get("fields", [])
            else:
                field["fields"] = []
        sanitized.append(field)
    if not sanitized:
        return {}
    return {"version": 1, "fields": sanitized}
