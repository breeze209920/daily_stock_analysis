from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from src.services.quant import jiayi_composite_score as jcs


def _snapshot_item(source: str, close: float, target: str) -> dict:
    return {
        "code": "600519",
        "name": "贵州茅台",
        "trade_date": "2026-10-16",
        "prediction": {
            "open": close,
            "high": close + 1,
            "low": close - 1,
            "close": close,
            "prev_close": close - 0.2,
            "source": source,
            "target_date": target,
        },
    }


def _ledger_row(source: str, close: float, target: str) -> dict:
    return {
        "stock_code": "600519",
        "stock_name": "贵州茅台",
        "as_of_date": "2026-10-16",
        "target_date": target,
        "predicted_at": "2026-10-16T20:30:00",
        "anchor_close": close - 0.2,
        "pred_open": close,
        "pred_high": close + 1,
        "pred_low": close - 1,
        "pred_close": close,
        "model_raw_close": close,
        "confidence": 61.0,
        "prob_up": 55.0,
        "range_low": close - 2,
        "range_high": close + 2,
        "engine_tier": source,
        "regime": None,
    }


def _patch_sources(monkeypatch, *, snapshot_item=None, ledger_row=None):
    monkeypatch.setattr(
        jcs,
        "peek_composite_snapshot",
        lambda: {"items": {"600519": snapshot_item} if snapshot_item else {}},
    )
    monkeypatch.setattr(
        "src.services.stock_pool.get_stock_readonly",
        lambda code: {},
    )
    monkeypatch.setattr(
        "src.services.quant.next_day_four_price_all.load_all",
        lambda: {},
    )
    monkeypatch.setattr(
        "src.services.kronos.next_day_ledger.latest_forecast",
        lambda code, target_date=None: ledger_row,
    )


def test_display_prefers_kronos_ledger_over_engine_snapshot(monkeypatch) -> None:
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    _patch_sources(
        monkeypatch,
        snapshot_item=_snapshot_item("engine", 100.0, today),
        ledger_row=_ledger_row("kronos", 101.0, today),
    )

    item = jcs.lookup_scores(["600519"])["600519"]
    prediction = item["prediction"]
    assert prediction["source"] == "kronos"
    assert prediction["close"] == 101.0
    assert prediction["display_fallback"] is False


def test_display_uses_stored_engine_when_kronos_is_absent(monkeypatch) -> None:
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    _patch_sources(
        monkeypatch,
        snapshot_item=None,
        ledger_row=_ledger_row("engine", 99.0, today),
    )

    item = jcs.lookup_scores(["600519"])["600519"]
    prediction = item["prediction"]
    assert prediction["source"] == "engine"
    assert prediction["close"] == 99.0
    assert prediction["display_fallback"] is True
    assert "Kronos 主引擎优先" in item["reasons"][0]
