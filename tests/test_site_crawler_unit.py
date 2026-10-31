# -*- coding: utf-8 -*-
"""全站爬虫离线单元测试：URL、解析、规则、JSON 解析与导出。"""

from __future__ import annotations

import json

from src.services.site_crawler.config import CrawlConfig
from src.services.site_crawler.exporter import RunWriter
from src.services.site_crawler.extractor import PageExtractor, apply_rules
from src.services.site_crawler.llm import LLMAdvisor, parse_json_object, summarize_structure
from src.services.site_crawler.models import CrawlPage, CrawlStats
from src.services.site_crawler.urls import (
    is_asset_url,
    is_same_site,
    next_page_url,
    normalize_url,
)


def test_normalize_url_strips_fragment_and_tracking():
    assert normalize_url("HTTPS://Example.COM/a/?utm_source=x&b=2&a=1#frag") == "https://example.com/a?a=1&b=2"
    assert normalize_url("/a", base="https://example.com/root/") == "https://example.com/a"
    assert normalize_url("javascript:void(0)") == ""
    assert normalize_url("mailto:a@b.com") == ""


def test_same_site_and_asset_filters():
    root = "https://news.example.com/"
    assert is_same_site("https://news.example.com/a", root)
    assert is_same_site("https://m.example.com/a", root)
    assert not is_same_site("https://other.com/a", root)
    assert is_asset_url("https://news.example.com/logo.png")
    assert not is_asset_url("https://news.example.com/article/1")


def test_next_page_url_increments_query():
    assert next_page_url("https://example.com/list?page=2&sort=new") == "https://example.com/list?page=3&sort=new"
    assert next_page_url("https://example.com/list") is None


HTML = """
<html lang="zh-CN">
<head>
  <title>示例文章</title>
  <meta name="description" content="描述">
  <meta name="keywords" content="股票,行情">
  <link rel="canonical" href="/article/1">
  <script type="application/ld+json">{"@type": "NewsArticle", "headline": "示例"}</script>
  <script>fetch('/api/list?page=2')</script>
</head>
<body>
  <main>
    <h1>示例文章</h1>
    <p>这是第一段正文，包含足够多的文字用于评分。</p>
    <p>这是第二段正文。</p>
    <table>
      <tr><th>字段</th><th>值</th></tr>
      <tr><td>价格</td><td>10.5</td></tr>
    </table>
    <a href="/next">下一页</a>
    <a href="?page=2">第 2 页</a>
    <a href="/article/2">相关文章</a>
    <a href="https://other.com/x">外站</a>
    <a href="/logo.png">图片</a>
    <button>加载更多</button>
    <div data-url="/dynamic/1">动态内容</div>
  </main>
</body>
</html>
"""


def test_extractor_collects_structure_links_and_hints():
    page = PageExtractor().extract("https://example.com/article/1", HTML)
    assert page.title == "示例文章"
    assert page.meta["description"] == "描述"
    assert page.headings[0] == {"level": 1, "text": "示例文章"}
    assert page.tables and page.tables[0][0] == {"字段": "价格", "值": "10.5"}
    assert page.json_ld and page.json_ld[0]["@type"] == "NewsArticle"
    kinds = {link.kind for link in page.links}
    assert {"internal", "external", "asset", "pagination"} <= kinds
    assert "https://example.com/next" in page.pagination_links
    assert page.dynamic_hints["loadMoreButtons"] == ["加载更多"]
    assert page.dynamic_hints["dataUrls"] == ["https://example.com/dynamic/1"]
    assert page.dynamic_hints["asyncEndpointHints"] == ["https://example.com/api/list?page=2"]
    assert page.priority["page_type"] in {"detail", "listing"}
    assert page.priority["level"] in {"high", "medium", "low"}


def test_apply_rules_supports_text_attr_list_and_nested_list():
    rules = {
        "version": 1,
        "fields": [
            {"name": "title", "selector": "h1", "type": "text"},
            {"name": "canonical", "selector": "link[rel=canonical]", "type": "attr", "attribute": "href"},
            {"name": "paragraphs", "selector": "p", "type": "text", "multiple": True},
            {
                "name": "rows",
                "selector": "table tr",
                "type": "list",
                "fields": [{"name": "cell", "selector": "th,td", "type": "text"}],
            },
        ],
    }
    result = apply_rules(HTML, rules)
    assert result["title"] == "示例文章"
    assert result["canonical"] == "/article/1"
    assert result["paragraphs"][0].startswith("这是第一段")
    assert result["rows"][1] == {"cell": "价格"}


def test_apply_rules_ignores_bad_rules_and_bad_selectors():
    assert apply_rules(HTML, None) == {}
    assert apply_rules(HTML, {"fields": "not-a-list"}) == {}
    assert apply_rules(HTML, {"fields": [{"name": "bad", "selector": ":::"}]}) == {"bad": None}


def test_parse_json_object_handles_fences_and_noise():
    text = 'prefix\n```json\n{"pageType": "detail", "priority": "high"}\n```\nsuffix'
    assert parse_json_object(text) == {"pageType": "detail", "priority": "high"}
    assert parse_json_object("no json here") is None


def test_llm_fallback_is_deterministic_and_structured():
    page = PageExtractor().extract("https://example.com/article/1", HTML)
    advisor = LLMAdvisor(mode="off")
    result = advisor.process_page(page, HTML)
    assert result["source"] == "disabled"
    assert result["pageType"] in {"detail", "listing", "unknown"}
    assert result["structured"]["summary"]
    assert result["structured"]["body"]


def test_summarize_structure_reports_tags_and_classes():
    html = '<html><body><main class="content"><article class="post"><p>x</p></article></main></body></html>'
    summary = summarize_structure(html)
    assert summary["hasMain"] is True
    assert summary["hasArticle"] is True
    assert any(item["class"] == "post" for item in summary["topClasses"])


def test_exporter_writes_all_formats(tmp_path):
    config = CrawlConfig(start_url="https://example.com/", output_dir=str(tmp_path), inline_html=True)
    page = PageExtractor().extract("https://example.com/article/1", HTML)
    crawl_page = CrawlPage(
        url="https://example.com/article/1",
        final_url="https://example.com/article/1",
        depth=0,
        status_code=200,
        content_type="text/html",
        html=HTML,
        extract=page,
        llm={"source": "disabled", "priority": "high"},
        structured={"summary": "摘要", "body": page.main_text},
        links_out=[link.to_dict() for link in page.links],
    )
    writer = RunWriter(config)
    writer.write_page(crawl_page)
    manifest = writer.finalize(
        config=config,
        stats=CrawlStats(start_url=config.start_url),
        failures=[],
    )
    assert (writer.run_dir / "pages.jsonl").exists()
    assert (writer.run_dir / "structured.jsonl").exists()
    assert (writer.run_dir / "pages.csv").exists()
    assert (writer.run_dir / "links.csv").exists()
    assert manifest["outputs"]["pages"] == str(writer.run_dir / "pages.jsonl")
    raw = json.loads((writer.run_dir / "pages.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert raw["url"] == "https://example.com/article/1"
    assert raw["html"] == HTML
    structured = json.loads((writer.run_dir / "structured.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert structured["structured"]["summary"] == "摘要"
    assert len((writer.run_dir / "links.csv").read_text(encoding="utf-8").splitlines()) > 1


def test_channel_api_key_falls_back_to_channel_env(monkeypatch):
    from src.services.site_crawler.llm import _channel_api_key

    monkeypatch.delenv("DEEPSEEK_API_KEYS", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("LLM_DEEPSEEK_API_KEY", "sk-channel")
    assert _channel_api_key("deepseek/deepseek-v4-flash") == "sk-channel"

    monkeypatch.setenv("LLM_DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-generic")
    assert _channel_api_key("deepseek/deepseek-v4-pro") == "sk-generic"
