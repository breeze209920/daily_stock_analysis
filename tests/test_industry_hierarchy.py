# -*- coding: utf-8 -*-
"""行业势力图：层级词典构建 / 两级聚合口径 / 词典缺失时的退路。"""
from __future__ import annotations

import json

import pytest

from src.services import industry_hierarchy_service as svc


class FakeFrame:
    """假 akshare DataFrame：只用到 ``to_dict('records')``。"""

    def __init__(self, records):
        self._records = list(records)

    def to_dict(self, _orient: str = "records"):
        return list(self._records)


class FakeAkshare:
    """一级 2 个 / 二级 3 个 / 成分股 5 只。"""

    def sw_index_first_info(self):
        return FakeFrame([
            {"行业代码": "801010.SI", "行业名称": "农林牧渔", "成份个数": 3},
            {"行业代码": "801080.SI", "行业名称": "电子", "成份个数": 2},
        ])

    def sw_index_second_info(self):
        return FakeFrame([
            {"行业代码": "801016.SI", "行业名称": "种植业", "上级行业": "农林牧渔", "成份个数": 2},
            {"行业代码": "801015.SI", "行业名称": "渔业", "上级行业": "农林牧渔", "成份个数": 1},
            {"行业代码": "801081.SI", "行业名称": "半导体", "上级行业": "电子", "成份个数": 2},
        ])

    def index_component_sw(self, symbol: str):
        table = {
            "801016": ["000998", "002041"],
            "801015": ["002069"],
            "801081": ["600584", "300782"],
        }
        return FakeFrame([{"证券代码": code} for code in table.get(symbol, [])])


ROWS = [
    ("000998", 5.0, 1.0e8),
    ("002041", -1.0, 2.0e8),
    ("002069", 2.0, 0.5e8),
    ("600584", 3.0, 3.0e8),
    ("300782", -3.0, 1.0e8),
    ("999999", 1.0, 1.0e8),   # 不属于任何行业 → unmatched
]


@pytest.fixture(autouse=True)
def _clear_caches():
    svc._hierarchy_cache = None
    svc._result_cache.clear()
    yield
    svc._hierarchy_cache = None
    svc._result_cache.clear()


def _write_hierarchy(tmp_path):
    payload = svc.build_hierarchy_payload(FakeAkshare())
    path = tmp_path / "industry_hierarchy.json"
    svc.save_hierarchy(payload, path)
    return payload, path


def test_build_hierarchy_payload_keeps_two_levels():
    payload = svc.build_hierarchy_payload(FakeAkshare())

    assert [level["name"] for level in payload["levels"]] == ["农林牧渔", "电子"]
    agriculture = payload["levels"][0]
    assert [child["name"] for child in agriculture["children"]] == ["种植业", "渔业"]
    assert agriculture["children"][0]["members"] == ["000998", "002041"]
    assert payload["missing_children"] == []
    assert payload["level_scheme"] == "申万"


def test_aggregate_rolls_up_from_level2_to_level1():
    payload = svc.build_hierarchy_payload(FakeAkshare())
    aggregated = svc.aggregate_hierarchy(ROWS, payload["levels"], min_members=2)

    names = {item["name"]: item for item in aggregated["industries"]}
    assert set(names) == {"农林牧渔", "电子"}

    # 二级：种植业（000998 +5 / 002041 -1）等权 = +2.00%，成交 3 亿；渔业只有 1 只被 min_members 过滤
    agriculture = names["农林牧渔"]
    child_names = [child["name"] for child in agriculture["children"]]
    assert child_names == ["种植业"]
    planting = agriculture["children"][0]
    assert planting["change_pct"] == 2.0
    assert planting["amount_yi"] == 3.0
    assert planting["up_count"] == 1 and planting["down_count"] == 1
    assert planting["leader"]["code"] == "000998"
    assert planting["laggard"]["code"] == "002041"

    # 一级：农林牧渔是「三只成分股等权」，不是「二级均值」
    assert agriculture["change_pct"] == 2.0          # (5 - 1 + 2) / 3
    assert agriculture["member_count"] == 3
    assert agriculture["member_total"] == 3
    assert agriculture["amount_yi"] == 3.5
    assert agriculture["up_count"] == 2 and agriculture["down_count"] == 1

    # 电子：(3 - 3) / 2 = 0
    electronics = names["电子"]
    assert electronics["change_pct"] == 0.0
    assert electronics["amount_yi"] == 4.0

    assert aggregated["universe_size"] == 6
    assert aggregated["unmatched_count"] == 1
    assert aggregated["matched_count"] == 5
    assert aggregated["stats"]["sub_industry_count"] == 2


def test_aggregate_keeps_level1_even_when_children_filtered():
    payload = svc.build_hierarchy_payload(FakeAkshare())
    aggregated = svc.aggregate_hierarchy(ROWS, payload["levels"], min_members=3)

    # 二级全部 < 3 只 → 一级节点仍在（一级本身是汇总口径，不参与过滤）
    names = {item["name"]: item for item in aggregated["industries"]}
    assert set(names) == {"农林牧渔", "电子"}
    assert all(item["children"] == [] for item in aggregated["industries"])
    assert names["农林牧渔"]["member_count"] == 3


def test_load_hierarchy_rejects_broken_files(tmp_path, monkeypatch):
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("DSA_INDUSTRY_HIERARCHY_PATH", str(broken))
    assert svc.load_hierarchy() is None

    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"levels": []}), encoding="utf-8")
    monkeypatch.setenv("DSA_INDUSTRY_HIERARCHY_PATH", str(empty))
    assert svc.load_hierarchy() is None


@pytest.mark.asyncio
async def test_force_graph_reports_missing_dictionary(tmp_path, monkeypatch):
    monkeypatch.setenv("DSA_INDUSTRY_HIERARCHY_PATH", str(tmp_path / "absent.json"))
    payload = await svc.build_industry_force_graph(use_cache=False)

    assert payload["success"] is False
    assert payload["data"] is None
    assert "industry_hierarchy" in payload["message"]


@pytest.mark.asyncio
async def test_force_graph_uses_snapshot_and_dictionary(tmp_path, monkeypatch):
    _, path = _write_hierarchy(tmp_path)
    monkeypatch.setenv("DSA_INDUSTRY_HIERARCHY_PATH", str(path))
    monkeypatch.setattr(svc, "_read_daily_snapshot", lambda trade_date=None, warehouse_path=None: {
        "trade_date": "2026-10-11",
        "rows": ROWS,
    })

    async def fake_industry_map():
        return {"000998": {"name": "隆平高科", "industry": "农业"}}

    monkeypatch.setattr(
        "src.services.industry_heatmap_service._load_industry_map",
        fake_industry_map,
    )

    payload = await svc.build_industry_force_graph(min_members=2, use_cache=False)

    assert payload["success"] is True
    data = payload["data"]
    assert data["trade_date"] == "2026-10-11"
    assert data["level_scheme"] == "申万"
    assert data["stats"]["industry_count"] == 2
    assert len(data["industries"][0]["children"]) >= 1
    # 名称词典命中时领涨股带名称，未命中时退回代码
    leader = data["industries"][0]["children"][0]["leader"]
    assert leader["code"] in {"000998", "002041", "600584", "300782"}


@pytest.mark.asyncio
async def test_force_graph_is_cached(tmp_path, monkeypatch):
    _, path = _write_hierarchy(tmp_path)
    monkeypatch.setenv("DSA_INDUSTRY_HIERARCHY_PATH", str(path))
    calls = {"count": 0}

    def snapshot(trade_date=None, warehouse_path=None):
        calls["count"] += 1
        return {"trade_date": "2026-10-11", "rows": ROWS}

    monkeypatch.setattr(svc, "_read_daily_snapshot", snapshot)

    async def fake_industry_map():
        return {}

    monkeypatch.setattr(
        "src.services.industry_heatmap_service._load_industry_map",
        fake_industry_map,
    )

    first = await svc.build_industry_force_graph(min_members=2)
    second = await svc.build_industry_force_graph(min_members=2)
    assert first["data"]["trade_date"] == second["data"]["trade_date"]
    assert calls["count"] == 1
