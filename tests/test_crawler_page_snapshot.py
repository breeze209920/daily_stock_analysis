# -*- coding: utf-8 -*-
"""全页采集落库：分片幂等合并、多页账本、校验与原子写。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from api.v1.endpoints import crawler as api


@pytest.fixture(autouse=True)
def _snapshot_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("DSA_CRAWLER_SNAPSHOT_DIR", str(tmp_path))
    return tmp_path


def _item(key: str, text: str = "content") -> dict:
    return {
        "itemKey": key,
        "id": key,
        "element": {"tag": "p", "text": text},
        "point": {"x": 10, "y": 20},
    }


def _upload(**overrides) -> api.PageSnapshotUpload:
    payload = {
        "stock_code": "600519",
        "run_id": "run-1",
        "page_url": "http://localhost:3000/app",
        "page_title": "Home",
        "round": 1,
        "progress": 1.0,
        "complete": True,
        "candidate_count": 3,
        "visited_segments": 1,
        "total_segments": 1,
        "coverage": {"phase": "complete"},
        "items": [],
        "page_key": "/app",
        "depth": 0,
        "link_count": 0,
        "links": [],
        "status": "ok",
    }
    payload.update(overrides)
    return api.PageSnapshotUpload(**payload)


def test_chunks_merge_without_overwriting_previous_chunk():
    first = api.save_page_snapshot(_upload(items=[_item("a"), _item("b")], chunk_index=0, total_chunks=2))
    second = api.save_page_snapshot(_upload(items=[_item("c")], chunk_index=1, total_chunks=2))

    assert first["pageItemCount"] == 2
    assert second["storedItems"] == 1
    assert second["pageItemCount"] == 3
    assert second["itemCount"] == 3

    stored = json.loads(api._snapshot_path("600519", "run-1").read_text(encoding="utf-8"))
    assert [item["itemKey"] for item in stored["items"]] == ["a", "b", "c"]


def test_duplicate_chunk_is_idempotent_and_allows_updates():
    api.save_page_snapshot(_upload(items=[_item("a", "old")]))
    api.save_page_snapshot(_upload(items=[_item("a", "old")]))
    result = api.save_page_snapshot(_upload(items=[_item("a", "new")]))

    assert result["pageItemCount"] == 1
    assert result["storedItems"] == 0
    stored = json.loads(api._snapshot_path("600519", "run-1").read_text(encoding="utf-8"))
    assert stored["items"][0]["element"]["text"] == "new"


def test_multiple_pages_are_kept_in_one_run_ledger():
    api.save_page_snapshot(_upload(items=[_item("a"), _item("b")], page_key="/app", page_url="http://localhost:3000/app"))
    result = api.save_page_snapshot(_upload(
        items=[_item("c")],
        page_key="/about",
        page_url="http://localhost:3000/about",
        depth=1,
        link_count=2,
        links=["http://localhost:3000/contact", "http://localhost:3000/help"],
    ))

    assert result["pageCount"] == 2
    assert result["itemCount"] == 3

    latest = api.latest_page_snapshot("600519")
    assert latest["pageCount"] == 2
    assert latest["itemCount"] == 3
    pages = {page["pageKey"]: page for page in latest["pages"]}
    assert pages["/app"]["itemCount"] == 2
    assert pages["/about"]["itemCount"] == 1
    assert pages["/about"]["depth"] == 1


def test_legacy_single_page_snapshot_migrates_into_ledger():
    path = api._snapshot_path("600519", "run-1")
    path.write_text(json.dumps({
        "runId": "run-1",
        "stockCode": "600519",
        "pageUrl": "http://localhost:3000/legacy",
        # 旧条目可能没有 itemKey，迁移时必须保留。
        "items": [_item("legacy"), {"element": {"tag": "p", "text": "unkeyed"}}],
        "updatedAt": "2026-01-01T00:00:00+08:00",
    }), encoding="utf-8")

    result = api.save_page_snapshot(_upload(items=[_item("fresh")], page_key="/fresh"))
    assert result["pageCount"] == 2
    assert result["itemCount"] == 3


def test_invalid_items_rejected_and_long_text_truncated():
    result = api.save_page_snapshot(_upload(
        items=[{"element": {"text": "no key"}}, _item("long", "x" * 5000)],
    ))

    assert result["itemsRejected"] == 1
    assert result["pageItemCount"] == 1
    stored = json.loads(api._snapshot_path("600519", "run-1").read_text(encoding="utf-8"))
    assert len(stored["items"][0]["element"]["text"]) == api.MAX_ITEM_TEXT
    assert stored["items"][0]["itemKey"] == "long"


def test_max_page_items_cap_marks_truncated(monkeypatch):
    monkeypatch.setattr(api, "MAX_PAGE_ITEMS", 2)
    result = api.save_page_snapshot(_upload(items=[_item("a"), _item("b"), _item("c")]))

    assert result["pageItemCount"] == 2
    assert result["itemsTruncated"] is True
    assert result["itemsRejected"] >= 1


def test_corrupt_snapshot_is_isolated_instead_of_read_crashing(tmp_path):
    path = api._snapshot_path("600519", "run-1")
    path.write_text("{broken", encoding="utf-8")

    assert api.latest_page_snapshot("600519") is None
    quarantined = list(Path(tmp_path).glob("600519__run-1.json.corrupt-*"))
    assert quarantined, "损坏文件应被隔离而不是静默删除"


def test_atomic_write_failure_keeps_previous_file(monkeypatch, tmp_path):
    api.save_page_snapshot(_upload(items=[_item("a")]))
    path = api._snapshot_path("600519", "run-1")
    before = path.read_text(encoding="utf-8")

    def _boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(api.os, "replace", _boom)
    with pytest.raises(OSError):
        api.save_page_snapshot(_upload(items=[_item("b")]))

    assert path.read_text(encoding="utf-8") == before
    assert not list(Path(tmp_path).glob(".*.tmp"))
