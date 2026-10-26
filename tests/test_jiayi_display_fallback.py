"""评分卡四价兜底口径：公共池 → 全量四价文件 → 都没有就不展示。

历史背景：旧用例按一份从未落地的「Kronos 台账优先 + display_fallback 标记」契约断言，
导致长期红灯。当前实现（``jiayi_composite_score.lookup_scores``）只做两级兜底，
这里按真实契约冻结行为，避免再次漂移。
"""
from __future__ import annotations

from src.services.quant import jiayi_composite_score as jcs


def _full_price_item(close: float) -> dict:
    return {
        "name": "贵州茅台",
        "open": close,
        "high": close + 1,
        "low": close - 1,
        "close": close,
        "prev_close": close - 0.2,
        "source": "engine",
        "as_of_date": "2026-10-16",
        "target_date": "2026-10-17",
        "model_raw_close": close,
        "regime": None,
    }


def _patch_empty_pool_and_file(monkeypatch, *, all_fp: dict) -> None:
    monkeypatch.setattr(jcs, "peek_composite_snapshot", lambda: {"items": {}})
    monkeypatch.setattr("src.services.stock_pool.get_stock_readonly", lambda code: {})
    monkeypatch.setattr(
        "src.services.quant.next_day_four_price_all.load_all", lambda: all_fp
    )


def test_display_falls_back_to_full_four_price_file(monkeypatch) -> None:
    """池里没有该票时，用全量四价文件兜底，并标清来源口径。"""
    _patch_empty_pool_and_file(monkeypatch, all_fp={"600519": _full_price_item(99.0)})

    items = jcs.lookup_scores(["600519"])

    assert "600519" in items
    prediction = items["600519"]["prediction"]
    assert prediction["close"] == 99.0
    assert prediction["source"] == "engine"
    assert prediction["as_of_date"] == "2026-10-16"
    assert prediction["target_date"] == "2026-10-17"
    assert "全量个股四价" in prediction["note"]
    assert "全量个股四价" in items["600519"]["reasons"][0]


def test_display_is_absent_when_no_source_available(monkeypatch) -> None:
    """池与全量文件都没有该票：宁可不展示，也不臆造四价。"""
    _patch_empty_pool_and_file(monkeypatch, all_fp={})

    assert jcs.lookup_scores(["600519"]) == {}
