# -*- coding: utf-8 -*-
"""下一交易日台账：入库校验状态与批量偏离校验测试。"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from src.services.kronos import next_day_ledger as ndl

_SHANGHAI = ZoneInfo("Asia/Shanghai")


def _days(offset: int) -> str:
    return (date.today() + timedelta(days=offset)).isoformat()


def _insert_row(conn: sqlite3.Connection, **kw) -> None:
    cols = ", ".join(kw)
    marks = ", ".join("?" for _ in kw)
    conn.execute(f"INSERT INTO next_day_forecasts ({cols}) VALUES ({marks})", tuple(kw.values()))


def test_record_forecast_persists_validation_status(tmp_path, monkeypatch):
    """写入即带校验状态：四价自洽 → passed，物理关系违规 → failed。"""
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "ledger.db"))

    base_summary = {
        "last_close": 10.0,
        "next_day_open": 10.1,
        "next_day_high": 10.3,
        "next_day_low": 9.9,
        "next_day_close": 10.2,
        "next_day_confidence": 50.0,
    }
    ok = ndl.record_forecast(
        stock_code="600519",
        stock_name="贵州茅台",
        as_of_date=_days(-1),
        target_date=_days(1),
        summary=base_summary,
        engine_tier="engine",
        now=_days(-1) + "T19:00:00",
        verify_on_record=False,
    )
    assert ok is True

    bad = ndl.record_forecast(
        stock_code="000001",
        stock_name="平安银行",
        as_of_date=_days(-1),
        target_date=_days(1),
        # 最高价低于开盘价：OHLC 物理关系不成立
        summary={**base_summary, "next_day_high": 10.0},
        engine_tier="engine",
        now=_days(-1) + "T19:00:00",
        verify_on_record=False,
    )
    assert bad is True

    rows = {r["stock_code"]: r for r in ndl.list_recent(days=30, limit=10)}
    assert rows["600519"]["validation_status"] == ndl.VALIDATION_PASSED
    assert rows["000001"]["validation_status"] == ndl.VALIDATION_FAILED


def test_validation_status_for_row_follows_grade_rules():
    """未核对保留静态结论；核对后严格按「精准/标准/偏离/错误」映射。"""
    base = {"anchor_close": 10.0, "pred_close": 10.0}
    assert ndl.validation_status_for_row({**base, "validation_status": "passed"}) == "passed"
    assert ndl.validation_status_for_row({**base, "validation_status": "failed"}) == "failed"
    assert ndl.validation_status_for_row(
        {**base, "unavailable_reason": "停牌"}
    ) == ndl.VALIDATION_SKIPPED

    def graded(dev: float) -> dict:
        return {
            **base,
            "actual_close": 10.0 + dev / 100.0 * 10.0,
            "dev_close_pct": dev,
        }

    assert ndl.validation_status_for_row(graded(0.5)) == ndl.VALIDATION_PASSED
    assert ndl.validation_status_for_row(graded(2.0)) == ndl.VALIDATION_PASSED
    assert ndl.validation_status_for_row(graded(3.0)) == ndl.VALIDATION_WARNING
    assert ndl.validation_status_for_row(graded(6.0)) == ndl.VALIDATION_FAILED


def test_validate_ledger_rewrites_statuses(tmp_path, monkeypatch):
    """批量校验：重算并回写 validation_status，汇总状态分布。"""
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "ledger.db"))
    conn = ndl._connect()
    try:
        common = {
            "as_of_date": _days(-1),
            "target_date": _days(1),
            "predicted_at": _days(-1) + "T19:00:00",
            "shrink_k": 1.0,
            "anchor_close": 10.0,
            "pred_close": 10.0,
            "created_at": _days(-1) + "T19:00:00",
            "engine_tier": "engine",
        }
        _insert_row(conn, stock_code="600001", actual_close=10.05, dev_close_pct=0.5,
                    validation_status="pending", **common)
        _insert_row(conn, stock_code="600002", validation_status="pending", **common)
        _insert_row(conn, stock_code="600003", actual_close=10.6, dev_close_pct=6.0,
                    validation_status="passed", **common)
        conn.commit()
    finally:
        conn.close()

    report = ndl.validate_ledger(with_precision=False)
    assert report["rows"] == 3
    assert report["checked"] == 2
    assert report["statuses"][ndl.VALIDATION_PASSED] == 1
    assert report["statuses"][ndl.VALIDATION_FAILED] == 1
    assert report["statuses"][ndl.VALIDATION_PENDING] == 1
    assert report["updated_rows"] >= 1

    rows = {r["stock_code"]: r for r in ndl.list_recent(days=30, limit=10)}
    assert rows["600001"]["validation_status"] == ndl.VALIDATION_PASSED
    assert rows["600002"]["validation_status"] == ndl.VALIDATION_PENDING
    assert rows["600003"]["validation_status"] == ndl.VALIDATION_FAILED


def test_suggest_model_params_reverses_shrink_coefficient():
    """参数建议：k = median((actual-锚点)/(raw-锚点))，只作用于 engine 档。"""
    rows = [
        {
            "engine_tier": "engine",
            "anchor_close": 10.0,
            "actual_close": 10.5,
            "raw_close": 11.0,
            "actual_high": 10.6,
            "raw_high": 11.2,
        },
        {
            "engine_tier": "kronos",
            "anchor_close": 10.0,
            "actual_close": 10.5,
            "raw_close": 11.0,
        },
    ]
    out = ndl.suggest_model_params(rows, min_samples=1)
    assert out["status"] == "ok"
    assert out["scope"] == "engine"
    assert out["samples"] == 1
    assert out["suggestions"]["KRONOS_NEXT_DAY_SHRINK"]["suggested_k"] == 0.5
    assert out["suggestions"]["KRONOS_NEXT_DAY_HIGH_SHRINK"]["suggested_k"] == 0.5
    # 没有 raw 的字段无法反推
    assert out["suggestions"]["KRONOS_NEXT_DAY_OPEN_ANCHOR"]["status"] == "insufficient_sample"


def test_suggest_model_params_requires_min_samples():
    out = ndl.suggest_model_params(
        [{"engine_tier": "engine", "anchor_close": 10.0, "actual_close": 10.5, "raw_close": 11.0}],
        min_samples=20,
    )
    assert out["status"] == "insufficient_sample"
    assert out["suggestions"] == {}


def test_daily_backtest_runs_batch_validation(tmp_path, monkeypatch):
    """盘后回测在回填后自动跑批量校验，结果挂在 validation 字段。"""
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "ledger.db"))
    monkeypatch.setattr(ndl, "latest_closed_session", lambda: None)
    monkeypatch.setattr(ndl, "warehouse_bar_count", lambda day: None)
    monkeypatch.setattr(ndl, "verify_pending", lambda **_: 0)

    out = ndl.run_daily_backtest(export=False)
    assert "validation" in out
    assert out["validation"]["rows"] == 0
    assert out["validation"]["validated_at"]


def test_iter_ledger_rows_pages_through_all_rows(tmp_path, monkeypatch):
    """批量校验按 id 分批扫全量，不受 list_recent 的条数上限约束。"""
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "ledger.db"))
    conn = ndl._connect()
    try:
        for idx in range(5):
            _insert_row(
                conn,
                stock_code=f"60001{idx}",
                as_of_date=_days(-1),
                target_date=_days(1),
                predicted_at=_days(-1) + "T19:00:00",
                shrink_k=1.0,
                anchor_close=10.0,
                pred_close=10.0,
                created_at=_days(-1) + "T19:00:00",
                engine_tier="engine",
                validation_status="pending",
            )
        conn.commit()
    finally:
        conn.close()

    rows = list(ndl._iter_ledger_rows(days=30, batch=2))
    assert [r["stock_code"] for r in rows] == [f"60001{i}" for i in range(5)]


def test_csv_export_includes_validation_status(tmp_path, monkeypatch):
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "ledger.db"))
    conn = ndl._connect()
    try:
        _insert_row(
            conn,
            stock_code="600001",
            as_of_date=_days(-1),
            target_date=_days(1),
            predicted_at=_days(-1) + "T19:00:00",
            shrink_k=1.0,
            anchor_close=10.0,
            pred_close=10.0,
            created_at=_days(-1) + "T19:00:00",
            engine_tier="engine",
            validation_status="passed",
        )
        conn.commit()
    finally:
        conn.close()
    csv_text = ndl.render_csv(days=30)
    assert "validation_status" in csv_text.splitlines()[0]
