# -*- coding: utf-8 -*-
"""公告采集 / 个股新闻（东财直连） / 爬虫 WS 推送的回归（2026-10-24）。"""

from __future__ import annotations

import asyncio
import json

import pandas as pd
import pytest

from src.nodes.data_sync.collectors.news.stock_news import StockNewsCollector
from src.nodes.data_sync.collectors.stock.announcement import AnnouncementCollector


def test_announcement_rows_are_normalized_and_deduped(monkeypatch):
    frame = pd.DataFrame(
        [
            {"代码": "600519", "名称": "贵州茅台", "公告标题": "关于分红", "公告类型": "分红", "公告日期": "2026-10-23", "网址": "https://x/1"},
            {"代码": "600519", "名称": "贵州茅台", "公告标题": "关于分红", "公告类型": "分红", "公告日期": "2026-10-23", "网址": "https://x/1"},
            {"代码": "000001", "名称": "平安银行", "公告标题": "业绩快报", "公告类型": "业绩", "公告日期": "2026-10-23", "网址": "https://x/2"},
            {"代码": "", "名称": "空代码", "公告标题": "应被忽略", "公告类型": "", "公告日期": "2026-10-23", "网址": ""},
        ]
    )
    monkeypatch.setattr("akshare.stock_notice_report", lambda symbol, date: frame)

    rows = AnnouncementCollector()._fetch_rows("20261023")

    assert len(rows) == 2  # 同一天同标题去重 + 空代码丢弃
    first = rows[0]
    assert first["ts_code"] == "600519"
    assert first["title"] == "关于分红"
    assert first["trade_date"] == "2026-10-23"
    assert first["_key"] == "600519_2026-10-23_关于分红"
    assert first["source"] == "eastmoney_notice"


def test_announcement_fetch_failure_returns_empty(monkeypatch):
    def boom(symbol, date):
        raise RuntimeError("upstream down")

    monkeypatch.setattr("akshare.stock_notice_report", boom)

    assert AnnouncementCollector()._fetch_rows("20261023") == []


def _jsonp(rows: list[dict]) -> str:
    body = {"code": 0, "result": {"cmsArticleWebOld": rows}}
    return "cb(" + json.dumps(body, ensure_ascii=False) + ")"


def test_stock_news_eastmoney_parses_jsonp_and_strips_tags(monkeypatch):
    payload = _jsonp(
        [
            {
                "title": "<em>贵州茅台</em>三季度净利增长",
                "content": "<p>正文</p>",
                "url": "https://n/1",
                "date": "2026-10-23 18:00:00",
            },
            {"title": "", "content": "", "url": "", "date": "2026-10-23"},
        ]
    )

    class _Resp:
        text = payload

        def raise_for_status(self):
            return None

    monkeypatch.setattr("httpx.get", lambda *a, **k: _Resp())

    news = StockNewsCollector._fetch_stock_news_eastmoney("600519.SH", 5)

    assert len(news) == 1
    assert news[0]["title"] == "贵州茅台三季度净利增长"
    assert news[0]["content"] == "正文"
    assert news[0]["datetime"] == "20261023180000"
    assert news[0]["source"] == "eastmoney_search"


def test_stock_news_eastmoney_handles_bad_payload(monkeypatch):
    class _Resp:
        text = "<html>waf</html>"

        def raise_for_status(self):
            return None

    monkeypatch.setattr("httpx.get", lambda *a, **k: _Resp())

    assert StockNewsCollector._fetch_stock_news_eastmoney("600519", 5) == []


def test_websocket_crawler_channel_filters_by_subscription():
    from src.nodes.web.websocket import ConnectionManager

    class _WS:
        def __init__(self):
            self.sent = []

        async def accept(self):
            return None

        async def send_json(self, message):
            self.sent.append(message)

    async def scenario():
        manager = ConnectionManager()
        ws = _WS()
        await manager.connect(ws, "u1")

        # 未订阅：不推送
        await manager.broadcast_crawler_ohlc("600519", {"schemaVersion": 1})
        assert ws.sent == []

        manager.subscribe_crawler("u1", "600519")
        await manager.broadcast_crawler_ohlc("600519", {"schemaVersion": 1})
        assert ws.sent[-1] == {"type": "crawler_ohlc", "code": "600519", "data": {"schemaVersion": 1}}

        await manager.broadcast_crawler_error("600519", "boom")
        assert ws.sent[-1] == {"type": "crawler_error", "code": "600519", "error": "boom"}

        # 关闭开关同时清空订阅
        manager.set_crawler_enabled("u1", False)
        sent_before = len(ws.sent)
        await manager.broadcast_crawler_ohlc("600519", {"schemaVersion": 1})
        assert len(ws.sent) == sent_before

    asyncio.run(scenario())


def test_websocket_reasoning_handshake_and_weather_subscribe(monkeypatch):
    """推理中枢握手：hello 回 hello_ack（声明 OHLC 契约），天气订阅周期被收敛到合法区间。"""
    import src.nodes.web.websocket as ws_module
    from fastapi import WebSocketDisconnect

    class _WS:
        def __init__(self, incoming):
            self.incoming = list(incoming)
            self.sent = []
            self.cookies = {}

        async def accept(self):
            return None

        async def close(self, code=1000, reason=""):
            return None

        async def send_json(self, message):
            self.sent.append(message)

        async def receive_text(self):
            # 让出一次控制权，使已调度的天气任务与取消真正落地
            await asyncio.sleep(0)
            if not self.incoming:
                raise WebSocketDisconnect(code=1000)
            return self.incoming.pop(0)

    scheduled = []

    async def _fake_weather_loop(websocket, interval):
        scheduled.append(interval)
        await asyncio.sleep(3600)

    monkeypatch.setattr(ws_module, "_weather_push_loop", _fake_weather_loop)
    monkeypatch.setattr(ws_module, "is_auth_enabled", lambda: False)
    monkeypatch.setattr(
        ws_module,
        "get_config",
        lambda: type("_Cfg", (), {"stock_platform_enabled": False})(),
    )

    ws = _WS([
        json.dumps({"type": "hello"}),
        json.dumps({"type": "weather_subscribe", "interval": 5}),
        json.dumps({"type": "weather_unsubscribe"}),
    ])

    async def scenario():
        # 端点内部捕获 WebSocketDisconnect 并做清理，正常返回
        await ws_module.websocket_endpoint(ws)

    asyncio.run(scenario())

    types = [message["type"] for message in ws.sent]
    assert types[0] == "connected"
    ack = next(message for message in ws.sent if message["type"] == "hello_ack")
    assert ack["protocol"] == 1
    assert ack["ohlc_contract"]["fields"] == ["date", "open", "high", "low", "close", "volume"]
    assert "weather_subscribed" in types
    assert scheduled == [10.0]


# ── 方案 1：渲染型采集 ────────────────────────────────────────────────────────


def test_render_page_falls_back_to_http_without_browser(monkeypatch):
    from src.services.crawler import renderer

    monkeypatch.setenv("DSA_CRAWLER_RENDERER", "http")

    class _Resp:
        status_code = 200
        text = "<html><head><title>t</title></head><body><div><span>hi</span></div></body></html>"

    monkeypatch.setattr("httpx.get", lambda *a, **k: _Resp())

    result = renderer.render_page("https://example.com/quote")

    assert result.ok is True
    assert result.rendered is False  # 没有浏览器时不谎报渲染
    assert result.scroll_steps == 0
    assert result.node_count >= 4
    assert result.text_node_count >= 1


def test_live_snapshot_uses_median_and_flags_conflicts(monkeypatch):
    from src.services.crawler import live_snapshot as ls

    class _Quote:
        def __init__(self, price, open_price, high, low, pre_close, ts):
            self.price = price
            self.open_price = open_price
            self.high = high
            self.low = low
            self.pre_close = pre_close
            self.change_pct = (price - pre_close) / pre_close * 100
            self.provider_timestamp = ts

    quotes = {
        "sina": _Quote(10.0, 10.0, 10.5, 9.8, 10.0, "2026-10-23 15:00:00"),
        "tencent": _Quote(10.6, 10.0, 10.7, 9.8, 10.0, "2026-10-23 15:00:01"),
    }

    class _Fetcher:
        def get_realtime_quote(self, code, source=None, **kwargs):
            return quotes.get(source)

    monkeypatch.setattr(ls, "_fetcher", lambda: _Fetcher())

    snapshot = ls.build_live_snapshot("600519", rendered_dom=True)

    assert snapshot["available"] is True
    assert snapshot["sourceCount"] == 2
    assert snapshot["price"] == pytest.approx(10.3)  # 中位数
    assert snapshot["renderedDom"] is True
    assert snapshot["tradeDate"] == "2026-10-23"
    assert [item["source"] for item in snapshot["conflicts"]].count("sina") >= 1


def test_live_snapshot_degrades_when_all_sources_fail(monkeypatch):
    from src.services.crawler import live_snapshot as ls

    class _Fetcher:
        def get_realtime_quote(self, code, source=None, **kwargs):
            raise RuntimeError("upstream down")

    monkeypatch.setattr(ls, "_fetcher", lambda: _Fetcher())

    snapshot = ls.build_live_snapshot("600519")

    assert snapshot["available"] is False
    assert snapshot["sourceCount"] == 0
    assert snapshot["sources"] == []


def _daily_frame(rows: int = 60) -> pd.DataFrame:
    close = [10.0 + index * 0.01 for index in range(rows)]
    return pd.DataFrame(
        {
            "date": pd.date_range("2026-07-01", periods=rows, freq="B").strftime("%Y-%m-%d").tolist(),
            "open": close,
            "high": [value * 1.01 for value in close],
            "low": [value * 0.99 for value in close],
            "close": close,
            "volume": [1000] * rows,
        }
    )


def test_build_ohlc_payload_fills_channels_snapshot_and_artifact(tmp_path, monkeypatch):
    import api.v1.endpoints.crawler as crawler_api
    from src.services.crawler.renderer import RenderResult

    monkeypatch.setattr(crawler_api, "_cache_dir", lambda: tmp_path)
    monkeypatch.setattr(crawler_api, "_dom_artifact_dir", lambda: tmp_path)
    monkeypatch.setattr(
        "src.core.kline_predictor.KLinePredictor._indicator_columns", lambda self, df: {}
    )

    class _Manager:
        def get_daily_data(self, code, days=180, min_rows=30):
            return _daily_frame(), "test-source"

    monkeypatch.setattr("data_provider.base.DataFetcherManager", _Manager)

    def _fake_render(url, **_kwargs):
        return RenderResult(
            url=url,
            ok=True,
            rendered=True,
            html="<html><body><div><canvas></canvas></div></body></html>",
            node_count=5,
            key_node_count=3,
            text_node_count=1,
            async_request_count=2,
            scroll_steps=3,
            async_urls=["https://api.example.com/a", "https://api.example.com/b"],
        )

    def _fake_snapshot(code, rendered_dom=False):
        return {
            "available": True,
            "tradeDate": "2026-10-23",
            "fetchedAt": "2026-10-23T15:00:00+08:00",
            "sourceCount": 2,
            "open": 10.0,
            "high": 10.5,
            "low": 9.8,
            "price": 10.3,
            "close": 10.3,
            "prevClose": 10.0,
            "changePct": 3.0,
            "renderedDom": rendered_dom,
            "conflicts": [{"field": "price", "source": "tencent"}],
            "sources": ["sina", "tencent"],
        }

    monkeypatch.setattr(crawler_api, "render_page", _fake_render)
    monkeypatch.setattr(crawler_api, "build_live_snapshot", _fake_snapshot)

    payload = crawler_api.build_ohlc_payload("600519")

    assert payload["crawlEngine"] == "playwright"
    assert payload["liveSnapshot"]["renderedDom"] is True
    assert payload["liveSnapshot"]["available"] is True
    kinds = {channel["kind"] for channel in payload["dynamicChannels"]}
    assert {"page-dom", "xhr", "quote-sina", "quote-tencent"} <= kinds
    assert payload["domArtifact"]["bytes"] > 0
    assert payload["domArtifact"]["sha256"]
    assert payload["dataQuality"]["rendered"] is True
    assert payload["dataQuality"]["sourceConflicts"] == 1
    assert payload["dataQuality"]["asyncRequests"] == 2


def test_build_ohlc_payload_survives_render_failure(tmp_path, monkeypatch):
    import api.v1.endpoints.crawler as crawler_api
    from src.services.crawler.renderer import RenderResult

    monkeypatch.setattr(crawler_api, "_cache_dir", lambda: tmp_path)
    monkeypatch.setattr(crawler_api, "_dom_artifact_dir", lambda: tmp_path)
    monkeypatch.setattr(
        "src.core.kline_predictor.KLinePredictor._indicator_columns", lambda self, df: {}
    )

    class _Manager:
        def get_daily_data(self, code, days=180, min_rows=30):
            return _daily_frame(), "test-source"

    monkeypatch.setattr("data_provider.base.DataFetcherManager", _Manager)
    monkeypatch.setattr(
        crawler_api,
        "render_page",
        lambda url: RenderResult(url=url, ok=False, rendered=False, error="boom"),
    )
    monkeypatch.setattr(
        crawler_api,
        "build_live_snapshot",
        lambda code, rendered_dom=False: {
            "available": False,
            "tradeDate": "2026-10-23",
            "fetchedAt": "2026-10-23T15:00:00+08:00",
            "sourceCount": 0,
            "open": None,
            "high": None,
            "low": None,
            "price": None,
            "close": None,
            "prevClose": None,
            "changePct": None,
            "renderedDom": False,
            "conflicts": [],
            "sources": [],
        },
    )

    payload = crawler_api.build_ohlc_payload("600519")

    assert payload["crawlEngine"] == "builtin-local"
    assert payload["domArtifact"] is None
    assert payload["dataQuality"]["rendered"] is False
    assert payload["liveSnapshot"]["available"] is False
    assert len(payload["bars"]) > 0  # OHLC 主链路不受影响
