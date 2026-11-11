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


def _snapshot_item(close: float) -> dict:
    return {
        "code": "600519",
        "name": "贵州茅台",
        "composite_score": 80,
        "confidence": "high",
        "scored": True,
        "prediction": {
            "open": close,
            "high": close + 1,
            "low": close - 1,
            "close": close,
            "prev_close": close - 0.2,
            "source": "panel",
            "as_of_date": "2026-11-06",
            "target_date": "2026-11-09",
            "range_low": close - 0.8,
            "range_high": close + 0.8,
            "prob_up": 55,
            "prob_raw": 0.55,
            "note": "融合四价",
        },
        "reasons": ["原评分理由"],
    }


def _ledger_row(close: float, *, tier: str = "kronos") -> dict:
    return {
        "stock_code": "600519",
        "stock_name": "贵州茅台",
        "as_of_date": "2026-11-06",
        "target_date": "2026-11-09",
        "prev_close": close - 0.5,
        "open": close,
        "high": close + 2,
        "low": close - 2,
        "close": close,
        "source": tier,
        "range_low": close - 1.5,
        "range_high": close + 1.5,
        "prob_up": 61,
        "prob_raw": 0.61,
    }


def test_prefer_ledger_overlays_ledger_row(monkeypatch) -> None:
    """prefer_ledger=True：目标日精确命中台账时，四价/锚点/L3 全部改读入库值（与四强榜同源）。"""
    snapshot_item = _snapshot_item(99.0)
    monkeypatch.setattr(jcs, "peek_composite_snapshot", lambda: {"items": {"600519": snapshot_item}})
    monkeypatch.setattr(
        "src.services.kronos.next_day_ledger.latest_forecast_full",
        lambda code: None,
    )
    monkeypatch.setattr(
        "src.services.kronos.next_day_ledger.forecast_for_day",
        lambda code, day: _ledger_row(100.0),
    )

    items = jcs.lookup_scores(["600519"], prefer_ledger=True)

    prediction = items["600519"]["prediction"]
    assert prediction["close"] == 100.0
    assert prediction["open"] == 100.0
    assert prediction["prev_close"] == 99.5
    assert prediction["source"] == "panel"  # 台账 kronos 档 → 面板口径
    assert prediction["ledger_synced"] is True
    assert prediction["range_low"] == 98.5
    assert prediction["range_high"] == 101.5
    assert prediction["prob_up"] == 61
    assert prediction["prob_raw"] == 0.61
    assert prediction["note"].startswith("入库台账口径·与四强榜同源；")
    assert items["600519"]["reasons"] == ["原评分理由"]
    # 快照缓存对象不被污染（交易链路等其它读取方仍看到原值）
    assert snapshot_item["prediction"]["close"] == 99.0
    assert "ledger_synced" not in snapshot_item["prediction"]


def test_prefer_ledger_keeps_original_when_no_ledger_row(monkeypatch) -> None:
    """台账无该目标日行：保持快照原值，不取 latest、不外推。"""
    snapshot_item = _snapshot_item(99.0)
    monkeypatch.setattr(jcs, "peek_composite_snapshot", lambda: {"items": {"600519": snapshot_item}})
    monkeypatch.setattr(
        "src.services.kronos.next_day_ledger.latest_forecast_full",
        lambda code: None,
    )
    monkeypatch.setattr(
        "src.services.kronos.next_day_ledger.forecast_for_day",
        lambda code, day: None,
    )

    items = jcs.lookup_scores(["600519"], prefer_ledger=True)

    prediction = items["600519"]["prediction"]
    assert prediction["close"] == 99.0
    assert prediction["target_date"] == "2026-11-09"
    assert "ledger_synced" not in prediction


def test_prefer_ledger_advances_to_newer_ledger_target(monkeypatch) -> None:
    """台账已有更新目标日（下一交易日批次先入库、快照未重建）：目标日与四价一起推进。

    反例：只按快照目标日精确匹配时，新批次永远读不到，T+0 固定四价停在旧日期。
    """
    snapshot_item = _snapshot_item(99.0)  # target_date = 2026-11-09
    monkeypatch.setattr(jcs, "peek_composite_snapshot", lambda: {"items": {"600519": snapshot_item}})
    monkeypatch.setattr(
        "src.services.kronos.next_day_ledger.latest_forecast_full",
        lambda code: {**_ledger_row(101.0), "as_of_date": "2026-11-11", "target_date": "2026-11-12"},
    )
    exact_calls = []
    monkeypatch.setattr(
        "src.services.kronos.next_day_ledger.forecast_for_day",
        lambda code, day: exact_calls.append(day),
    )

    items = jcs.lookup_scores(["600519"], prefer_ledger=True)

    prediction = items["600519"]["prediction"]
    assert prediction["target_date"] == "2026-11-12"
    assert prediction["as_of_date"] == "2026-11-11"
    assert prediction["close"] == 101.0
    assert prediction["ledger_synced"] is True
    # 已经有更新行时不再按旧目标日精确查询（避免读到旧批次）
    assert exact_calls == []
    # 快照缓存对象未被污染
    assert snapshot_item["prediction"]["target_date"] == "2026-11-09"


def test_prefer_ledger_never_rolls_back_to_older_target(monkeypatch) -> None:
    """台账最新目标日比快照更旧：保持快照，绝不回退到更早的目标日。"""
    snapshot_item = _snapshot_item(99.0)
    monkeypatch.setattr(jcs, "peek_composite_snapshot", lambda: {"items": {"600519": snapshot_item}})
    monkeypatch.setattr(
        "src.services.kronos.next_day_ledger.latest_forecast_full",
        lambda code: {**_ledger_row(90.0), "target_date": "2026-11-02"},
    )
    monkeypatch.setattr(
        "src.services.kronos.next_day_ledger.forecast_for_day",
        lambda code, day: None,
    )

    items = jcs.lookup_scores(["600519"], prefer_ledger=True)

    prediction = items["600519"]["prediction"]
    assert prediction["target_date"] == "2026-11-09"
    assert prediction["close"] == 99.0
    assert "ledger_synced" not in prediction


def test_prefer_ledger_default_off_does_not_touch_ledger(monkeypatch) -> None:
    """默认 prefer_ledger=False：交易链路口径不变，完全不读台账。"""
    monkeypatch.setattr(jcs, "peek_composite_snapshot", lambda: {"items": {"600519": _snapshot_item(99.0)}})
    calls = []

    def _spy(code, day):
        calls.append((code, day))
        return _ledger_row(100.0)

    monkeypatch.setattr("src.services.kronos.next_day_ledger.forecast_for_day", _spy)

    items = jcs.lookup_scores(["600519"])

    assert items["600519"]["prediction"]["close"] == 99.0
    assert calls == []
