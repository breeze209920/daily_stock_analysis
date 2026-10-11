# -*- coding: utf-8 -*-
"""全行业分类热力图服务单测：纯离线，不依赖 Mongo / DuckDB / 外网。

覆盖三类断言：
1. 聚合口径（等权涨跌幅、涨跌家数、成交额、领涨/领跌、未归行业计数、成分股下限过滤）；
2. 降级路径（行业词典不可用 / 日线仓库读取失败都必须返回 ``success=False`` 而不是抛异常）；
3. 复用行为（结果缓存命中不重复读仓库、``trade_date`` 透传）。
"""

import asyncio
from typing import Any, Dict, List, Optional, Tuple

import pytest

from src.services import industry_heatmap_service as svc

INDUSTRY_MAP: Dict[str, Dict[str, str]] = {
    "600000": {"name": "浦发银行", "industry": "货币金融服务"},
    "600001": {"name": "甲公司", "industry": "货币金融服务"},
    "600002": {"name": "乙公司", "industry": "货币金融服务"},
    "600003": {"name": "丙公司", "industry": "货币金融服务"},
    # 停牌股（pct_chg 为空）：行业已知，只累计成交额
    "600004": {"name": "己公司", "industry": "货币金融服务"},
    "300001": {"name": "特锐德", "industry": "研究和试验发展"},
    "300002": {"name": "丁公司", "industry": "研究和试验发展"},
    "300003": {"name": "戊公司", "industry": "研究和试验发展"},
    # industry 为空 → 不计入任何行业
    "000001": {"name": "无行业公司", "industry": ""},
}

# (code, pct_chg, amount)
SNAPSHOT_ROWS: List[Tuple[Any, Any, Any]] = [
    ("600000", 1.0, 1.0e8),
    ("600001", 2.0, 2.0e8),
    ("600002", 3.0, 3.0e8),
    ("600003", -1.0, 4.0e8),
    ("600004", None, 1.0e8),
    ("300001", -2.0, 5.0e8),
    ("300002", -3.0, 6.0e8),
    ("300003", -4.0, 7.0e8),
    ("000001", 9.0, 8.0e8),
    ("999999", 5.0, 9.0e8),  # 词典里没有该 code
]


@pytest.fixture(autouse=True)
def _reset_module_caches():
    svc._industry_map_cache = None
    svc._result_cache.clear()
    yield
    svc._industry_map_cache = None
    svc._result_cache.clear()


def _run(coro):
    return asyncio.run(coro)


def _patch_ok(
    monkeypatch: pytest.MonkeyPatch,
    rows: Optional[List[Tuple[Any, Any, Any]]] = None,
    mapping: Optional[Dict[str, Dict[str, str]]] = None,
) -> Dict[str, int]:
    """把词典与仓库读口替换成内存桩，返回一个调用计数器。"""
    calls = {"snapshot": 0, "map": 0, "trade_date": None}

    async def _fake_map() -> Dict[str, Dict[str, str]]:
        calls["map"] += 1
        return INDUSTRY_MAP if mapping is None else mapping

    def _fake_snapshot(trade_date=None, warehouse_path=None) -> Dict[str, Any]:
        calls["snapshot"] += 1
        calls["trade_date"] = trade_date
        return {"trade_date": "2026-10-08", "rows": SNAPSHOT_ROWS if rows is None else rows}

    monkeypatch.setattr(svc, "_load_industry_map", _fake_map)
    monkeypatch.setattr(svc, "_read_daily_snapshot", _fake_snapshot)
    return calls


def test_clamp_min_members_收敛到合法区间():
    assert svc.clamp_min_members(3) == 3
    assert svc.clamp_min_members("7") == 7
    assert svc.clamp_min_members(0) == 1
    assert svc.clamp_min_members(-5) == 1
    assert svc.clamp_min_members(999) == svc._MAX_MIN_MEMBERS
    assert svc.clamp_min_members("abc") == svc._DEFAULT_MIN_MEMBERS
    assert svc.clamp_min_members(None) == svc._DEFAULT_MIN_MEMBERS


def test_aggregate_等权涨跌幅与统计口径():
    result = svc._aggregate(SNAPSHOT_ROWS, INDUSTRY_MAP, 3)
    by_name = {item["name"]: item for item in result["industries"]}

    assert set(by_name) == {"货币金融服务", "研究和试验发展"}
    # 货币金融服务：pct 1/2/3/-1 等权 = 1.25，停牌股只并成交额不入均值
    bank = by_name["货币金融服务"]
    assert bank["change_pct"] == pytest.approx(1.25)
    assert (bank["member_count"], bank["up_count"], bank["down_count"], bank["flat_count"]) == (4, 3, 1, 0)
    assert bank["amount_yi"] == pytest.approx(11.0)
    assert bank["leader"]["code"] == "600002"
    assert bank["leader"]["change_pct"] == pytest.approx(3.0)
    assert bank["laggard"]["code"] == "600003"

    # 研究和试验发展：pct -2/-3/-4 等权 = -3.0
    rd = by_name["研究和试验发展"]
    assert rd["change_pct"] == pytest.approx(-3.0)
    assert rd["member_count"] == 3
    assert rd["amount_yi"] == pytest.approx(18.0)

    # 行业按涨跌幅降序
    assert [item["name"] for item in result["industries"]] == ["货币金融服务", "研究和试验发展"]
    # 未归行业：行业为空 1 只 + 词典缺 code 1 只
    assert result["unmatched_count"] == 2
    assert result["matched_count"] == 7
    assert result["industry_total"] == 2
    assert result["total_amount_yi"] == pytest.approx(46.0)
    assert result["stats"] == {
        "industry_count": 2,
        "up_industries": 1,
        "down_industries": 1,
        "flat_industries": 0,
        "avg_change_pct": pytest.approx(-0.88),
        "median_change_pct": pytest.approx(-0.88),
    }


def test_aggregate_按成分股下限过滤小行业():
    result = svc._aggregate(SNAPSHOT_ROWS, INDUSTRY_MAP, 4)

    assert [item["name"] for item in result["industries"]] == ["货币金融服务"]
    # 行业总数（过滤前）仍如实返回，便于前端说明「全行业」规模
    assert result["industry_total"] == 2
    assert result["stats"]["industry_count"] == 1


def test_build_成功返回热力图载荷(monkeypatch: pytest.MonkeyPatch):
    calls = _patch_ok(monkeypatch)

    payload = _run(svc.build_industry_heatmap())

    assert payload["success"] is True
    data = payload["data"]
    assert data["trade_date"] == "2026-10-08"
    assert data["min_members"] == 3
    assert data["universe_size"] == len(SNAPSHOT_ROWS)
    assert data["matched_count"] == 7
    assert data["unmatched_count"] == 2
    assert data["total_amount_yi"] == pytest.approx(46.0)
    assert len(data["industries"]) == 2
    assert data["generated_at"]
    assert calls["snapshot"] == 1
    assert calls["map"] == 1


def test_build_结果缓存命中不重复读仓库(monkeypatch: pytest.MonkeyPatch):
    calls = _patch_ok(monkeypatch)

    first = _run(svc.build_industry_heatmap(min_members=3))
    second = _run(svc.build_industry_heatmap(min_members=3))

    assert calls["snapshot"] == 1
    assert calls["map"] == 1
    assert second is first

    # 口径不同 → 不同缓存键，必须重新聚合
    _run(svc.build_industry_heatmap(min_members=5))
    assert calls["snapshot"] == 2


def test_build_trade_date_透传到仓库读口(monkeypatch: pytest.MonkeyPatch):
    calls = _patch_ok(monkeypatch)

    _run(svc.build_industry_heatmap(trade_date="2026-09-30"))

    assert calls["trade_date"] == "2026-09-30"


def test_build_仓库读取失败时降级不抛错(monkeypatch: pytest.MonkeyPatch):
    async def _fake_map():
        return INDUSTRY_MAP

    def _boom(trade_date=None, warehouse_path=None):
        raise RuntimeError("Conflicting lock is held")

    monkeypatch.setattr(svc, "_load_industry_map", _fake_map)
    monkeypatch.setattr(svc, "_read_daily_snapshot", _boom)

    payload = _run(svc.build_industry_heatmap())

    assert payload["success"] is False
    assert payload["data"] is None
    assert "日线仓库繁忙" in payload["message"]


def test_build_行业词典不可用时降级不抛错(monkeypatch: pytest.MonkeyPatch):
    async def _boom():
        raise RuntimeError("mongo not initialized")

    monkeypatch.setattr(svc, "_load_industry_map", _boom)

    payload = _run(svc.build_industry_heatmap())

    assert payload["success"] is False
    assert "行业归属词典不可用" in payload["message"]


def test_build_行业词典为空时给出同步提示(monkeypatch: pytest.MonkeyPatch):
    calls = _patch_ok(monkeypatch, mapping={})

    payload = _run(svc.build_industry_heatmap())

    assert payload["success"] is False
    assert "stock_basic" in payload["message"]
    assert calls["snapshot"] == 0


def test_aggregate_空快照返回空行业列表():
    result = svc._aggregate([], INDUSTRY_MAP, 3)

    assert result["industries"] == []
    assert result["matched_count"] == 0
    assert result["unmatched_count"] == 0
    assert result["stats"]["avg_change_pct"] == 0.0
    assert result["stats"]["median_change_pct"] == 0.0
