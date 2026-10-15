# -*- coding: utf-8 -*-
"""大盘预报留存台账回归：留存幂等 / 只写一次 / 回填 / 汇总口径。"""

from __future__ import annotations

import sqlite3

import pytest

from src.services import market_forecast_ledger as mfl


def _forecast(**overrides) -> dict:
    data = {
        "schema_version": "v1",
        "status": "ok",
        "anchor_trade_date": "2026-10-15",
        "target_trade_date": "2026-10-16",
        "direction": {
            "label": "down",
            "composite_score": -0.2684,
            "confidence": "高",
            "confidence_score": 0.8,
            "probabilities": {"up": 0.0433, "flat": 0.27, "down": 0.6867},
        },
        "volatility": {"expected_range_pct": 1.58},
        "data_support": {"completeness": 0.8571, "missing_dimensions": ["资金流向"]},
        "dimensions": [{"key": "trend", "label": "指数技术面", "score": -0.4}],
    }
    data.update(overrides)
    return data


@pytest.fixture()
def ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("MARKET_FORECAST_LEDGER_PATH", str(tmp_path / "mkt.db"))
    monkeypatch.setenv("MARKET_FORECAST_LEDGER", "1")
    return tmp_path / "mkt.db"


def _rows(path):
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM market_forecasts")]
    finally:
        conn.close()


def test_record_persists_probabilities_and_is_idempotent(ledger):
    assert mfl.record_forecast(_forecast()) is True
    # 同一目标日重复留存：不覆盖、不报错（保留「当时给了什么」）
    changed = _forecast(direction={
        "label": "up", "composite_score": 0.9, "confidence": "高", "confidence_score": 0.9,
        "probabilities": {"up": 0.9, "flat": 0.05, "down": 0.05}})
    assert mfl.record_forecast(changed) is False

    rows = _rows(ledger)
    assert len(rows) == 1
    row = rows[0]
    assert row["target_trade_date"] == "2026-10-16"
    assert row["prob_up"] == pytest.approx(0.0433)
    assert row["prob_down"] == pytest.approx(0.6867)
    assert row["label"] == "down"
    assert row["composite_score"] == pytest.approx(-0.2684)
    assert row["missing_dimensions"] == '["资金流向"]'


def test_record_without_target_is_skipped(ledger):
    assert mfl.record_forecast(_forecast(target_trade_date=None)) is False
    assert mfl.list_recent(days=90) == []


def test_record_disabled_by_env(ledger, monkeypatch):
    monkeypatch.setenv("MARKET_FORECAST_LEDGER", "0")
    assert mfl.record_forecast(_forecast()) is False
    assert mfl.list_recent(days=90) == []


def test_verify_backfills_realised_market_once(ledger, monkeypatch):
    """回填口径：等权全市场平均涨跌幅 + 上涨家数占比；幂等只写一次。"""
    mfl.record_forecast(_forecast(target_trade_date="2026-10-14"))
    monkeypatch.setattr(mfl, "_market_history_map", lambda: {
        "2026-10-14": {"avg_pct": -1.23, "up_ratio": 0.176, "stock_count": 5360}})

    assert mfl.verify_pending(now=__import__("datetime").date(2026, 10, 15)) == 1
    row = _rows(ledger)[0]
    assert row["actual_avg_pct"] == pytest.approx(-1.23)
    assert row["actual_up_ratio"] == pytest.approx(0.176)
    assert row["verified_at"]

    # 二次回填不改写
    assert mfl.verify_pending(now=__import__("datetime").date(2026, 10, 15)) == 0
    assert _rows(ledger)[0]["actual_avg_pct"] == pytest.approx(-1.23)


def test_verify_skips_future_target_days(ledger, monkeypatch):
    mfl.record_forecast(_forecast(target_trade_date="2026-10-16"))
    monkeypatch.setattr(mfl, "_market_history_map", lambda: {
        "2026-10-16": {"avg_pct": 0.5, "up_ratio": 0.6, "stock_count": 5000}})

    assert mfl.verify_pending(now=__import__("datetime").date(2026, 10, 15)) == 0
    assert _rows(ledger)[0]["actual_avg_pct"] is None


def test_stats_reports_brier_and_skill(ledger, monkeypatch):
    mfl.record_forecast(_forecast(target_trade_date="2026-10-13"))
    mfl.record_forecast(_forecast(
        target_trade_date="2026-10-14",
        direction={"label": "up", "composite_score": 0.4, "confidence": "中",
                   "confidence_score": 0.6,
                   "probabilities": {"up": 0.6, "flat": 0.2, "down": 0.2}}))
    monkeypatch.setattr(mfl, "_market_history_map", lambda: {
        "2026-10-13": {"avg_pct": 0.9, "up_ratio": 0.544, "stock_count": 842},
        "2026-10-14": {"avg_pct": -2.0, "up_ratio": 0.176, "stock_count": 5360}})
    mfl.verify_pending(now=__import__("datetime").date(2026, 10, 15))

    summary = mfl.stats(days=90)
    assert summary["verified"] == 2
    assert summary["actual_counts"] == {"up": 1, "flat": 0, "down": 1}
    # 一天判对（10-13 预测 down 实际 up = 错；10-14 预测 up 实际 down = 错）→ 命中 0
    assert summary["direction_hit_rate_pct"] == pytest.approx(0.0)
    assert 0.0 <= summary["brier"] <= 2.0
    assert summary["prior_up_mean"] == pytest.approx((0.0433 + 0.6) / 2, abs=1e-4)
