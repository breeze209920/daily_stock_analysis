# -*- coding: utf-8 -*-
"""入库后实时风控接口的分级 / 收盘口径回归（纯计算，不触网、不读写台账）。"""

from __future__ import annotations

import pytest

from api.v1.endpoints.kronos_ledger import _build_live_item, _final_deviation

ROW = {
    "stock_code": "688655",
    "stock_name": "迅捷兴",
    "target_date": "2026-10-29",
    "anchor_close": 49.90,
    "display_open": 49.57,
    "display_high": 51.95,
    "display_low": 44.94,
    "display_close": 50.38,
    "actual_open": 48.20,
    "actual_high": 51.03,
    "actual_low": 45.54,
    "actual_close": 45.57,
}


def _quote(**overrides) -> dict:
    data = {
        "open": 48.20, "price": 45.57, "high": 51.03, "low": 45.54,
        "prev_close": 49.90, "change_pct": -8.68,
        "market_phase": "postmarket", "is_trading": False,
        "trade_date": "2026-10-29", "updated_at": "2026-10-29 15:00:03",
    }
    data.update(overrides)
    return data


def test_intraday_break_below_predicted_low_is_danger():
    """盘中实际最低跌破预测最低 → danger（前端红色脉冲），并给出运行高/低/最新。"""
    quote = _quote(
        market_phase="intraday", is_trading=True, price=44.60,
        high=48.60, low=44.20, updated_at="2026-10-29 10:31:02",
    )
    item = _build_live_item(ROW, quote, band_warn_pct=0.3)

    assert item["phase"] == "trading"
    assert item["final"] is False
    assert item["risk_level"] == "danger"
    assert item["breach"]["position"] == "below"
    assert item["track"]["high"] == pytest.approx(48.60)
    assert item["track"]["low"] == pytest.approx(44.20)
    assert item["track"]["last"] == pytest.approx(44.60)
    assert "broke_predicted_low" in [a["code"] for a in item["alerts"]]


def test_closed_row_is_final_and_prefers_ledger_actual():
    """收盘后：final=True、phase=closed，最终偏差优先用台账 actual_*（source=actual）。"""
    item = _build_live_item(ROW, _quote(), band_warn_pct=0.3)

    assert item["phase"] == "closed"
    assert item["final"] is True
    assert item["risk_level"] == "closed"
    dev = item["final_deviation"]
    assert dev["source"] == "actual"
    # 台账口径：(预测 − 实际) / 实际 × 100
    assert dev["close_pct"] == pytest.approx((50.38 - 45.57) / 45.57 * 100, abs=0.01)
    assert dev["open_pct"] == pytest.approx((49.57 - 48.20) / 48.20 * 100, abs=0.01)


def test_final_deviation_falls_back_to_last_quote_when_actual_missing():
    """台账尚未回填实际值时退回最后一笔行情，并显式标注 source=live，不冒充台账值。"""
    row = {k: v for k, v in ROW.items() if not k.startswith("actual_")}
    item = _build_live_item(row, _quote(), band_warn_pct=0.3)

    dev = item["final_deviation"]
    assert dev["source"] == "live"
    assert dev["actual"]["close"] == pytest.approx(45.57)
    assert dev["close_pct"] == pytest.approx((50.38 - 45.57) / 45.57 * 100, abs=0.01)


def test_final_deviation_none_without_quote_or_actual():
    """既无台账实际值、也无行情时返回 None，不编造终值。"""
    row = {k: v for k, v in ROW.items() if not k.startswith("actual_")}
    assert _final_deviation(row, {"dynamic": {}}) is None
