# -*- coding: utf-8 -*-
"""次日预测台账的「锚点新鲜度 + 覆盖」契约（2026-11-06）。

背景：四价偏离的第一性来源不是模型参数，而是锚点与首写锁定。
2026-11-04 实测 ``written=1 / skipped=5373``——早批用陈旧锚点写入的行把收盘后的
正式行挡在外面，任何调参都无法修正已经落库的错误值。

这里锁住四条契约：
① 锚点日 = 目标日上一交易日 → ``anchor_source=fresh / row_state=canonical``；
② 锚点日更早 → ``stale / provisional``；
③ fresh 行可以覆盖 stale 行，且旧值进入 ``next_day_supersedes`` 留档；
④ 两条 fresh 行之间仍然「首写优先」，不因重算而改写。
"""

from __future__ import annotations

import sqlite3

import pytest

from src.services.kronos import next_day_ledger as ndl

ANCHOR_FRESH_DAY = "2026-11-06"      # 周五
ANCHOR_STALE_DAY = "2026-11-05"      # 周四
TARGET_DAY = "2026-11-09"            # 下周一
WRITE_NOW = "2026-11-06T20:00:00"


@pytest.fixture()
def ledger_path(tmp_path, monkeypatch):
    path = tmp_path / "ledger.db"
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(path))
    monkeypatch.delenv("KRONOS_NEXT_DAY_LEDGER_DISABLE_WRITE", raising=False)
    return path


def _summary(close: float = 10.2) -> dict:
    return {
        "last_close": 10.0,
        "next_day_open": 10.05,
        "next_day_high": 10.3,
        "next_day_low": 9.9,
        "next_day_close": close,
    }


def _record(anchor: str, close: float = 10.2) -> bool:
    return ndl.record_forecast(
        stock_code="600000",
        stock_name="浦发银行",
        as_of_date=anchor,
        target_date=TARGET_DAY,
        summary=_summary(close),
        market="cn",
        engine_tier="engine",
        now=WRITE_NOW,
        verify_on_record=False,
    )


def _row(path) -> dict:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        return dict(conn.execute("SELECT * FROM next_day_forecasts").fetchone())
    finally:
        conn.close()


def test_fresh_anchor_is_canonical(ledger_path):
    assert _record(ANCHOR_FRESH_DAY) is True
    row = _row(ledger_path)
    assert row["anchor_source"] == ndl.ANCHOR_FRESH
    assert row["row_state"] == ndl.ROW_CANONICAL
    assert row["params_json"]


def test_stale_anchor_is_provisional(ledger_path):
    assert _record(ANCHOR_STALE_DAY) is True
    row = _row(ledger_path)
    assert row["anchor_source"] == ndl.ANCHOR_STALE
    assert row["row_state"] == ndl.ROW_PROVISIONAL


def test_fresh_supersedes_stale_and_keeps_audit(ledger_path):
    assert _record(ANCHOR_STALE_DAY, close=10.8) is True
    assert _record(ANCHOR_FRESH_DAY, close=10.2) is True

    row = _row(ledger_path)
    assert row["pred_close"] == pytest.approx(10.2)
    assert row["as_of_date"] == ANCHOR_FRESH_DAY
    assert row["anchor_source"] == ndl.ANCHOR_FRESH

    conn = sqlite3.connect(str(ledger_path))
    try:
        archived = conn.execute("SELECT * FROM next_day_supersedes").fetchall()
    finally:
        conn.close()
    assert len(archived) == 1
    assert archived[0][5] == pytest.approx(10.0)   # old_anchor_close
    assert archived[0][6] == pytest.approx(10.8)   # old_pred_close


def test_fresh_row_stays_immutable(ledger_path):
    assert _record(ANCHOR_FRESH_DAY, close=10.2) is True
    assert _record(ANCHOR_FRESH_DAY, close=9.5) is False
    assert _row(ledger_path)["pred_close"] == pytest.approx(10.2)


def test_display_prediction_records_provenance(ledger_path, monkeypatch):
    """P0f：评分快照展示的四价必须落台账，且带 source_path。"""
    from src.services.quant.jiayi_composite_score import _record_display_prediction

    monkeypatch.setattr(ndl, "_anchor_is_unfinished", lambda *a, **k: False)
    _record_display_prediction(
        "600000",
        {
            "open": 10.05, "high": 10.3, "low": 9.9, "close": 10.2,
            "raw_open": 10.05, "raw_high": 10.3, "raw_low": 9.9, "raw_close": 10.2,
            "prev_close": 10.0, "confidence": 0.6,
            "prob_up": 52.0, "prob_source": "model-band", "prob_sigma_pct": 2.1,
            "source": "engine", "regime": "normal",
            "band_mode": "v3", "band_width_pre_pct": 3.5,
            "as_of_date": ANCHOR_FRESH_DAY, "target_date": TARGET_DAY,
        },
    )
    row = _row(ledger_path)
    assert row["source_path"] == "score-snapshot"
    assert row["model_version"] == "engine"
    assert row["pred_close"] == pytest.approx(10.2)
    assert row["as_of_date"] == ANCHOR_FRESH_DAY
    assert row["anchor_source"] == ndl.ANCHOR_FRESH


def test_unfinished_anchor_is_not_recorded(ledger_path, monkeypatch):
    """盘中快照（锚点未收盘）不得写台账。"""
    from src.services.quant.jiayi_composite_score import _record_display_prediction

    monkeypatch.setattr(ndl, "_anchor_is_unfinished", lambda *a, **k: True)
    _record_display_prediction(
        "600000",
        {
            "open": 10.05, "high": 10.3, "low": 9.9, "close": 10.2,
            "prev_close": 10.0, "source": "engine",
            "as_of_date": ANCHOR_FRESH_DAY, "target_date": TARGET_DAY,
        },
    )
    if not ledger_path.exists():
        return
    conn = sqlite3.connect(str(ledger_path))
    try:
        count = conn.execute("SELECT count(*) FROM next_day_forecasts").fetchone()[0]
    finally:
        conn.close()
    assert count == 0
