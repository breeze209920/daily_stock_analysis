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
from datetime import date

import pytest

from src.core.trading_calendar import nth_trading_day
from src.services.kronos import next_day_ledger as ndl

# 日期必须相对「今天」动态推导：台账会拒绝目标日早于写入日的记录，
# 写死 2026-11 的日期会让用例随时间自然失效。
_TODAY = date.today()
ANCHOR_STALE_DAY = nth_trading_day("cn", _TODAY, 1).isoformat()
ANCHOR_FRESH_DAY = nth_trading_day("cn", _TODAY, 2).isoformat()
TARGET_DAY = nth_trading_day("cn", _TODAY, 3).isoformat()
WRITE_NOW = f"{ANCHOR_FRESH_DAY}T20:00:00"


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


def test_latest_forecast_full_returns_newest_usable_target(ledger_path):
    """展示侧取「最新目标日」：更新的不可用行不能挡路，可用时返回新目标日的全字段。

    反例：评分快照按日构建、四价按票生成，只按快照目标日精确匹配会永远读不到新批次，
    T+0 固定四价停在旧日期（线上 11-12 已入库仍显示 11-11）。
    """
    ndl.ensure_schema()
    day1 = nth_trading_day("cn", _TODAY, 2).isoformat()
    day2 = nth_trading_day("cn", _TODAY, 3).isoformat()
    insert_sql = (
        "INSERT INTO next_day_forecasts (stock_code, stock_name, as_of_date, target_date,"
        " predicted_at, created_at, anchor_close, shrink_k, pred_open, pred_high, pred_low,"
        " pred_close, engine_tier, range_low, range_high, prob_up, unavailable_reason)"
        " VALUES (?, ?, ?, ?, ?, ?, 10.0, 0.2, 10.1, 10.3, 9.9, ?, 'engine', 9.8, 10.4, 55.0, ?)"
    )
    conn = sqlite3.connect(str(ledger_path))
    try:
        # 600000：最新目标日不可用 → 退回上一可用目标日
        conn.execute(insert_sql, ("600000", "浦发银行", day1, day1, f"{day1}T20:00:00", f"{day1}T20:00:00", 10.2, None))
        conn.execute(insert_sql, ("600000", "浦发银行", day2, day2, f"{day2}T20:00:00", f"{day2}T20:00:00", 0.0, "no_bars"))
        # 600001：两个目标日都可用 → 取最新的 day2
        conn.execute(insert_sql, ("600001", "邯郸钢铁", day1, day1, f"{day1}T20:00:00", f"{day1}T20:00:00", 10.2, None))
        conn.execute(insert_sql, ("600001", "邯郸钢铁", day2, day2, f"{day2}T20:00:00", f"{day2}T20:00:00", 11.5, None))
        conn.commit()
    finally:
        conn.close()

    old = ndl.latest_forecast_full("600000")
    assert old["target_date"] == day1
    assert old["close"] == pytest.approx(10.2)

    newest = ndl.latest_forecast_full("600001")
    assert newest["target_date"] == day2
    assert newest["as_of_date"] == day2
    assert newest["prev_close"] == pytest.approx(10.0)
    assert newest["close"] == pytest.approx(11.5)
    assert newest["open"] == pytest.approx(10.1)
    assert newest["high"] == pytest.approx(10.3)
    assert newest["low"] == pytest.approx(9.9)
    assert newest["source"] == "engine"
    assert newest["range_low"] == pytest.approx(9.8)
    assert newest["range_high"] == pytest.approx(10.4)
    assert newest["prob_up"] == pytest.approx(55.0)
    # 无留存的标的返回 None，不外推
    assert ndl.latest_forecast_full("600002") is None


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

def test_validate_forecast_contract_accepts_next_session():
    """锚点日 + 下一交易日：口径自洽，允许进产物与台账。"""
    result = ndl.validate_forecast_contract(
        stock_code="600000",
        as_of_date=ANCHOR_FRESH_DAY,
        target_date=TARGET_DAY,
        market="cn",
    )
    assert result["ok"] is True
    assert result["issues"] == []
    assert result["expected_target"] == TARGET_DAY


def test_validate_forecast_contract_rejects_non_next_session():
    """目标日不是锚点日的下一交易日（跨日错位）必须阻断。"""
    result = ndl.validate_forecast_contract(
        stock_code="600000",
        as_of_date=ANCHOR_STALE_DAY,
        target_date=TARGET_DAY,
        market="cn",
    )
    assert result["ok"] is False
    assert "target_not_next_session" in result["blocking"]


def test_validate_forecast_contract_rejects_missing_dates():
    result = ndl.validate_forecast_contract(
        stock_code="600000", as_of_date=None, target_date=None, market="cn",
    )
    assert result["ok"] is False
    assert result["blocking"] == ["missing_date"]
