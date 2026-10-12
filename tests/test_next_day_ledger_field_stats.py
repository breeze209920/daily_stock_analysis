# -*- coding: utf-8 -*-
"""下一交易日台账：四价分字段精准率口径测试。"""
from __future__ import annotations

import sqlite3
from datetime import date

from src.services.kronos import next_day_ledger as ndl


def test_should_retain_next_day_forecast_default_and_force():
    """默认只留「非交易时段 + 无盘中降级」的正式预测；force 是显式补跑开关。"""
    from src.services.kronos.service import _should_retain_next_day_forecast

    # 正式留存：收盘后、无降级
    assert _should_retain_next_day_forecast(intraday_degraded=False, session_in_progress=False)
    # 盘中 / 降级：默认不写（原设计：锚点会随价移动，且会挡住收盘后的正式行）
    assert not _should_retain_next_day_forecast(intraday_degraded=False, session_in_progress=True)
    assert not _should_retain_next_day_forecast(intraday_degraded=True, session_in_progress=False)
    # 显式补跑：允许写
    assert _should_retain_next_day_forecast(
        intraday_degraded=True, session_in_progress=True, force=True
    )
from src.services.quant import next_day_fusion_ledger as fusion_ledger


def _insert_row(conn: sqlite3.Connection, **kw) -> None:
    cols = ", ".join(kw)
    marks = ", ".join("?" for _ in kw)
    conn.execute(f"INSERT INTO next_day_forecasts ({cols}) VALUES ({marks})", tuple(kw.values()))


def _seed(db_path, monkeypatch) -> None:
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(db_path))
    conn = ndl._connect()
    try:
        today = date.today().isoformat()
        common = {
            "as_of_date": today,
            "target_date": today,
            "predicted_at": today + "T17:00:00",
            "shrink_k": 1.0,
            "confidence": 50.0,
            "raw_open": None,
            "raw_high": None,
            "raw_low": None,
            "raw_close": None,
            "range_low": None,
            "range_high": None,
            "range_risk": None,
            "verified_at": today + "T18:40:00",
            "created_at": today + "T17:00:00",
        }
        _insert_row(
            conn,
            stock_code="600001",
            stock_name="A",
            market="main",
            anchor_close=10.0,
            pred_open=10.05, pred_high=10.80, pred_low=9.50, pred_close=10.20,
            actual_open=10.00, actual_high=10.50, actual_low=9.70, actual_close=10.10,
            **common,
        )
        _insert_row(
            conn,
            stock_code="300001",
            stock_name="B",
            market="growth",
            anchor_close=20.0,
            pred_open=20.10, pred_high=20.30, pred_low=19.60, pred_close=19.80,
            actual_open=20.00, actual_high=20.50, actual_low=19.80, actual_close=19.90,
            **common,
        )
        conn.commit()
    finally:
        conn.close()


def test_field_stats_per_price(tmp_path, monkeypatch):
    _seed(tmp_path / "ledger.db", monkeypatch)

    result = ndl.stats(days=7)

    assert result["verified"] == 2
    fields = result["fields"]

    assert fields["open"]["n"] == 2
    assert fields["open"]["hit_1pct"] == 100.0

    assert fields["high"]["n"] == 2
    assert fields["high"]["hit_1pct"] == 50.0
    assert fields["high"]["containment_pct"] == 50.0

    assert fields["low"]["hit_1pct"] == 0.0
    assert fields["low"]["hit_25pct"] == 100.0
    assert fields["low"]["containment_pct"] == 100.0

    assert fields["close"]["hit_1pct"] == 100.0
    assert fields["close"]["direction_hit_rate_pct"] == 100.0

    band = fields["band"]
    assert band["n"] == 2
    assert band["pred_width_mean_pct"] == 8.25
    assert band["actual_width_mean_pct"] == 5.75
    assert band["both_contained_pct"] == 50.0

    assert set(result["by_market"]) == {"main", "growth"}


def test_field_stats_empty_ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "empty.db"))

    result = ndl.stats(days=7)

    assert result["verified"] == 0
    assert set(result["fields"]) >= {"open", "high", "low", "close"}
    assert result["fields"]["open"]["n"] == 0
    assert result["field_thresholds_pct"]["hit_1pct"] == 1.0


def test_schema_migration_adds_attribution_columns(tmp_path, monkeypatch):
    db = tmp_path / "old.db"
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(db))
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE next_day_forecasts ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, stock_code TEXT NOT NULL, "
        "target_date TEXT NOT NULL, as_of_date TEXT NOT NULL, predicted_at TEXT NOT NULL, "
        "anchor_close REAL NOT NULL, shrink_k REAL NOT NULL, created_at TEXT NOT NULL, "
        "UNIQUE(stock_code, target_date))"
    )
    conn.commit()
    conn.close()

    upgraded = ndl._connect()
    cols = {row[1] for row in upgraded.execute("PRAGMA table_info(next_day_forecasts)")}
    upgraded.close()

    for name in (
        "model_raw_open", "model_raw_high", "model_raw_low", "model_raw_close",
        "model_raw_physical_invalid", "model_raw_limit_clipped",
        "model_raw_gap_pct", "model_raw_amplitude_pct",
        "model_raw_first_bar_dispersion_pct",
        "consensus_score", "path_calibration_factor", "regime",
    ):
        assert name in cols


def test_record_forecast_stores_attribution(tmp_path, monkeypatch):
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "ledger.db"))
    summary = {
        "last_close": 10.0,
        "next_day_open": 10.0, "next_day_high": 10.5, "next_day_low": 9.8, "next_day_close": 10.1,
        "next_day_raw_open": 10.2, "next_day_raw_high": 10.5, "next_day_raw_low": 9.8, "next_day_raw_close": 10.2,
        "next_day_model_raw_open": 10.4, "next_day_model_raw_high": 10.6,
        "next_day_model_raw_low": 9.7, "next_day_model_raw_close": 10.5,
        "next_day_model_raw_physical_invalid": False,
        "next_day_model_raw_limit_clipped": True,
        "next_day_model_raw_gap_pct": 4.0,
        "next_day_model_raw_amplitude_pct": 9.0,
        "next_day_model_raw_first_bar_dispersion_pct": 4.8,
        "next_day_confidence": 55.0,
        "next_day_consensus_score": 0.0,
        "path_calibration_factor": 0.55,
        "next_day_regime": {
            "board": "main", "limit_up_count": 1, "is_limit_up": True, "vol_bucket": "high",
        },
    }

    assert ndl.record_forecast(
        stock_code="600001", stock_name="A",
        as_of_date=date.today(), target_date=date.today(),
        summary=summary, market="cn",
    )

    row = ndl.list_recent(days=7, code="600001")[0]
    assert row["model_raw_close"] == 10.5
    assert row["model_raw_physical_invalid"] == 0
    assert row["model_raw_limit_clipped"] == 1
    assert row["model_raw_gap_pct"] == 4.0
    assert row["model_raw_amplitude_pct"] == 9.0
    assert row["model_raw_first_bar_dispersion_pct"] == 4.8
    assert row["consensus_score"] == 0.0
    assert row["path_calibration_factor"] == 0.55
    assert "limit_up_count" in (row["regime"] or "")


def test_list_recent_attaches_display_four_prices_from_fusion_ledger(tmp_path, monkeypatch):
    """留存行要带上「展示口径」四价（融合后），否则历史视图与卡片同一天两个数。"""
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("KRONOS_NEXT_DAY_FUSION_LEDGER_PATH", str(tmp_path / "fusion.db"))
    today = date.today().isoformat()
    summary = {
        "last_close": 10.0,
        "next_day_open": 10.1, "next_day_high": 10.5, "next_day_low": 9.8, "next_day_close": 10.2,
    }
    assert ndl.record_forecast(
        stock_code="600001", stock_name="A",
        as_of_date=today, target_date=today, summary=summary, market="cn",
    )
    assert fusion_ledger.record_fusion(
        stock_code="600001", stock_name="A",
        prediction={
            "as_of_date": today, "target_date": today,
            "open": 10.15, "high": 10.6, "low": 9.75, "close": 10.35,
            "fusion": {"combined_support": 0.1, "adjust_pct": 0.12, "atr_pct": 1.0},
        },
    )

    row = ndl.list_recent(days=7, code="600001")[0]
    assert row["display_source"] == "fusion"
    assert row["display_close"] == 10.35
    assert row["pred_close"] == 10.2  # 收缩后口径仍保留，供三线对照


def test_list_recent_without_fusion_row_leaves_display_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("KRONOS_NEXT_DAY_FUSION_LEDGER_PATH", str(tmp_path / "fusion.db"))
    today = date.today().isoformat()
    assert ndl.record_forecast(
        stock_code="600002", stock_name="B",
        as_of_date=today, target_date=today,
        summary={"last_close": 10.0, "next_day_open": 10.0, "next_day_high": 10.3,
                 "next_day_low": 9.9, "next_day_close": 10.1},
        market="cn",
    )
    row = ndl.list_recent(days=7, code="600002")[0]
    assert row["display_close"] is None
    assert row["display_source"] is None
