# -*- coding: utf-8 -*-
"""爬虫后端最小闭环：OHLC 产物结构 / 缓存 / 页面快照落库（2026-10-24）。

前端 `api/crawler.ts` 一直调用 `/api/v1/crawler/*` 但后端 404，这里先锁住三件事：
① 产物结构与前端契约一致（schemaVersion / bars / latestBar / checksum）；
② 同一次抓取写盘后 `/latest` 能读回同一份（checksum 相同）；
③ 页面快照按 run 幂等覆盖，并按股票取最近一次、条目可截断。
"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import pytest

from api.v1.endpoints import crawler as crawler_api
from src.services.crawler.renderer import RenderResult


def _synthetic_daily(rows: int = 80) -> pd.DataFrame:
    today = date.today()
    dates = [today - timedelta(days=rows - 1 - index) for index in range(rows)]
    closes = [10.0 + index * 0.05 for index in range(rows)]
    return pd.DataFrame(
        {
            "date": dates,
            "open": [value - 0.02 for value in closes],
            "high": [value + 0.08 for value in closes],
            "low": [value - 0.08 for value in closes],
            "close": closes,
            "volume": [1_000_000.0] * rows,
        }
    )


@pytest.fixture()
def isolated_dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("DSA_CRAWLER_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("DSA_CRAWLER_SNAPSHOT_DIR", str(tmp_path / "snapshots"))
    monkeypatch.setenv("DSA_CRAWLER_DOM_ARTIFACT_DIR", str(tmp_path / "dom"))
    return tmp_path


def test_build_ohlc_payload_matches_contract_and_caches(isolated_dirs, monkeypatch):
    from src.services.crawler.renderer import RenderResult

    def fake_daily(self, code, days=180, min_rows=30, **kwargs):
        return _synthetic_daily(), "unit-test"

    monkeypatch.setattr(
        "data_provider.base.DataFetcherManager.get_daily_data",
        fake_daily,
        raising=True,
    )
    # 采集增强部分离线固定下来：不打外网、不起浏览器
    monkeypatch.setattr(
        crawler_api,
        "render_page",
        lambda url, **_kwargs: RenderResult(
            url=url,
            ok=True,
            rendered=False,
            html="<html><body><div>quote</div></body></html>",
            node_count=3,
            key_node_count=1,
            text_node_count=1,
        ),
    )
    monkeypatch.setattr(
        crawler_api,
        "build_live_snapshot",
        lambda code, rendered_dom=False: {
            "available": False,
            "tradeDate": None,
            "fetchedAt": "2026-10-24T15:00:00+08:00",
            "sourceCount": 0,
            "open": None,
            "high": None,
            "low": None,
            "price": None,
            "close": None,
            "prevClose": None,
            "changePct": None,
            "renderedDom": rendered_dom,
            "conflicts": [],
            "sources": [],
        },
    )

    payload = crawler_api.build_ohlc_payload("600519", days=60, max_bars=30)

    assert payload["schemaVersion"] == 1
    assert payload["stockCode"] == "600519"
    assert payload["source"] == "unit-test"
    assert payload["crawlEngine"] == "builtin-http"
    assert 0 < len(payload["bars"]) <= 30
    assert payload["latestBar"] == payload["bars"][-1]
    assert isinstance(payload["checksum"], str) and len(payload["checksum"]) == 64
    assert payload["indicators"]["ma"]["ma20"] is not None
    assert payload["dataQuality"]["bars"] == len(payload["bars"])
    assert [channel["kind"] for channel in payload["dynamicChannels"]] == ["page-dom"]
    assert payload["domArtifact"]["bytes"] > 0

    # 写盘后 /latest 读回同一份（checksum 一致）
    cached = crawler_api.cached_payload("600519")
    assert cached is not None
    assert cached["checksum"] == payload["checksum"]

    status = crawler_api.crawler_status()
    assert status["cacheEntries"] >= 1
    assert any(entry["stockCode"] == "600519" for entry in status["cachedCodes"])
    assert status["engine"] in {"playwright", "builtin-http"}


def test_page_snapshot_is_idempotent_per_run_and_truncates(isolated_dirs):
    first = crawler_api.PageSnapshotUpload(
        stock_code="600519",
        run_id="run-20261024-a",
        page_url="https://example.com/quote/600519",
        page_title="贵州茅台",
        round=1,
        progress=0.4,
        complete=False,
        candidate_count=12,
        visited_segments=2,
        total_segments=5,
        coverage={"sections": 2},
        # 分片账本按 itemKey 幂等合并，无稳定 key 的条目会被拒收（itemsRejected）。
        items=[{"itemKey": f"k{index}", "i": index} for index in range(3)],
    )
    stored = crawler_api.save_page_snapshot(first)
    assert stored["storedItems"] == 3
    assert stored["complete"] is False

    second = first.model_copy(
        update={
            "round": 2,
            "progress": 1.0,
            "complete": True,
            "items": [{"itemKey": "k0", "i": 0}, {"itemKey": "k3", "i": 3}],
        }
    )
    crawler_api.save_page_snapshot(second)

    latest = crawler_api.latest_page_snapshot("600519", max_items=10)
    assert latest is not None
    assert latest["runId"] == "run-20261024-a"
    assert latest["scanRound"] == 2
    assert latest["complete"] is True
    # 重复的 k0 不新增，k3 追加 → 3 + 1 = 4（旧版「后一片覆盖前一片」的断言已随合并语义改写）
    assert latest["itemCount"] == 4
    assert latest["itemsTruncated"] is False

    many = crawler_api.PageSnapshotUpload(
        stock_code="600519",
        run_id="run-20261024-b",
        progress=1.0,
        complete=True,
        items=[{"itemKey": f"m{index}", "i": index} for index in range(5)],
    )
    crawler_api.save_page_snapshot(many)
    truncated = crawler_api.latest_page_snapshot("600519", max_items=2)
    assert truncated is not None
    assert truncated["runId"] == "run-20261024-b"
    assert truncated["itemCount"] == 5
    assert len(truncated["items"]) == 2
    assert truncated["itemsTruncated"] is True


def test_crawler_routes_declared():
    paths = {route.path for route in crawler_api.router.routes}
    assert {
        "/status",
        "/run",
        "/latest/{stock_code}",
        "/page-snapshot",
        "/page-snapshot/latest/{stock_code}",
    } <= paths


def test_rsi_and_indicator_status_helpers():
    # 单调上涨：无下跌幅度 → RSI 100；单调下跌 → RSI 0
    assert crawler_api._rsi([10 + index for index in range(16)]) == 100.0
    assert crawler_api._rsi([25 - index for index in range(16)]) == 0.0
    assert crawler_api._rsi([10.0] * 16) is None  # 无波动无法定义 RS，返回 None 而不是 0/100

    assert crawler_api._ma_alignment(3, 2, 1) == "多排"
    assert crawler_api._ma_alignment(1, 2, 3) == "空排"
    assert crawler_api._ma_alignment(1, 3, 2) == "纠缠"
    assert crawler_api._ma_alignment(1, None, 3) is None

    assert crawler_api._macd_status(1.0, 0.5, 0.2) == "多头"
    assert crawler_api._macd_status(0.5, 1.0, -0.2) == "空头"
    assert crawler_api._macd_status(1.0, 1.0, 0.0) == "震荡"

    assert crawler_api._rsi_status(75) == "超买"
    assert crawler_api._rsi_status(25) == "超卖"
    assert crawler_api._rsi_status(50) == "中性"

    assert crawler_api._kdj_status(85, 90) == "超买"
    assert crawler_api._kdj_status(10, 15) == "超卖"
    assert crawler_api._kdj_status(60, 50) == "多头"
    assert crawler_api._kdj_status(40, 50) == "空头"


def test_payload_fills_rsi_and_boll_width(isolated_dirs, monkeypatch):
    """前端面板的 MACD / RSI / BOLL 三格不能恒为 `--`。"""

    def fake_daily(self, code, days=180, min_rows=30, **kwargs):
        return _synthetic_daily(), "unit-test"

    monkeypatch.setattr(
        "data_provider.base.DataFetcherManager.get_daily_data",
        fake_daily,
        raising=True,
    )
    monkeypatch.setattr(crawler_api, "render_page", lambda url, **_kwargs: RenderResult(url=url))
    monkeypatch.setattr(
        crawler_api,
        "build_live_snapshot",
        lambda code, rendered_dom=False: {"available": False, "sources": [], "conflicts": [], "renderedDom": False},
    )

    payload = crawler_api.build_ohlc_payload("600519", days=60, max_bars=30)
    indicators = payload["indicators"]

    # 合成序列单调上涨 → RSI 100 / 超买
    assert indicators["rsi"]["value"] == 100.0
    assert indicators["rsi"]["status"] == "超买"
    assert isinstance(indicators["boll"]["widthPct"], float)
    assert indicators["boll"]["widthPct"] > 0
    assert indicators["ma"]["alignment"] in {"多排", "空排", "纠缠"}
    assert indicators["macd"]["status"] in {"多头", "空头", "震荡"}
    assert indicators["kdj"]["status"] in {"超买", "超卖", "多头", "空头"}
