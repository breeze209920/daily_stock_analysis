# -*- coding: utf-8 -*-
"""盘中动态四价留痕台账的契约回归（不触网）。"""
from __future__ import annotations

from datetime import datetime

import pytest

from src.services import intraday_four_price_ledger as ifp


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("INTRADAY_FOURPRICE_LEDGER_PATH", str(tmp_path / "ifp.db"))
    monkeypatch.setenv("INTRADAY_FOURPRICE_LEDGER", "1")
    yield


def _dynamic():
    return {"session": "intraday", "session_progress": 0.25, "last": 8.30, "vwap": 8.28,
            "prev_close": 8.27, "change_pct": 0.36, "trade_date": "2026-10-16"}


def _forecast():
    return {"open": 8.34, "high": 8.47, "low": 8.22, "close": 8.31,
            "remaining_extent": 0.12, "amplitude": 0.25, "amplitude_source": "fixed_band",
            "method": "remaining_vol", "progress": 0.25}


def test_checkpoint_buckets_are_30_minutes_and_lunch_collapses():
    day = lambda h, m: datetime(2026, 10, 16, h, m)  # noqa: E731
    assert ifp.checkpoint_for(day(9, 20)) == "0930"   # 盘前归到开盘前那一槽
    assert ifp.checkpoint_for(day(9, 40)) == "0930"
    assert ifp.checkpoint_for(day(10, 20)) == "1000"
    assert ifp.checkpoint_for(day(12, 5)) == "1130"   # 午休归到上午最后一槽
    assert ifp.checkpoint_for(day(14, 45)) == "1430"
    assert ifp.checkpoint_for(day(16, 10)) == "1430"  # 收盘后归到最后一槽


def test_record_is_idempotent_per_checkpoint():
    at = datetime(2026, 10, 16, 10, 5)

    assert ifp.record_snapshot(stock_code="600623", trade_date="2026-10-16",
                               dynamic=_dynamic(), dynamic_forecast=_forecast(), now=at) is True
    # 同一检查点再写一次：不产生第二行（幂等），但仍返回成功
    assert ifp.record_snapshot(stock_code="600623", trade_date="2026-10-16",
                               dynamic=_dynamic(), dynamic_forecast=_forecast(), now=at) is True

    conn = ifp._connect()
    try:
        rows = conn.execute("SELECT checkpoint, dyn_high, dyn_low FROM intraday_four_price").fetchall()
    finally:
        conn.close()
    assert rows == [("1000", 8.47, 8.22)]

    # 换一个检查点 → 允许再留一行
    ifp.record_snapshot(stock_code="600623", trade_date="2026-10-16",
                        dynamic=_dynamic(), dynamic_forecast=_forecast(),
                        now=datetime(2026, 10, 16, 10, 35))
    assert ifp.summary("2026-10-16")["samples"] == 0   # 还没回填实际 → 不参与精度汇总


def test_summary_reports_mape_and_coverage_after_backfill():
    at = datetime(2026, 10, 16, 10, 5)
    ifp.record_snapshot(stock_code="600623", trade_date="2026-10-16",
                        dynamic=_dynamic(), dynamic_forecast=_forecast(), now=at)
    conn = ifp._connect()
    try:
        conn.execute(
            "UPDATE intraday_four_price SET actual_open=8.25, actual_high=8.50,"
            " actual_low=8.20, actual_close=8.40 WHERE stock_code='600623'")
        conn.commit()
    finally:
        conn.close()

    out = ifp.summary("2026-10-16")
    block = out["by_checkpoint"]["1000"]
    assert block["n"] == 1
    # 预估收盘 8.31 vs 实际 8.40 → 偏差 -1.07%（预测偏低）
    assert block["close_bias_pct"] == pytest.approx(-1.07, abs=0.02)
    # 预测高 8.47 < 实际高 8.50 → 没包住；预测低 8.22 > 实际低 8.20 → 也没包住
    assert block["cover_high_pct"] == 0.0
    assert block["cover_low_pct"] == 0.0


def test_disabled_ledger_writes_nothing(monkeypatch):
    monkeypatch.setenv("INTRADAY_FOURPRICE_LEDGER", "0")
    assert ifp.record_snapshot(stock_code="600623", trade_date="2026-10-16",
                               dynamic=_dynamic(), dynamic_forecast=_forecast(),
                               now=datetime(2026, 10, 16, 10, 5)) is False
    assert ifp.summary()["samples"] == 0


# --- 数据丢失护栏（上游无最新价 → 不写半成品留痕） -------------------------

def test_complete_forecast_passthrough_when_complete():
    forecast = _forecast()
    out, reason = ifp.complete_forecast(forecast, _dynamic())
    assert out == forecast and reason is None


def test_complete_forecast_fallback_uses_visible_anchor():
    """无最新价时只用可见锚点（dyn_open/prev_close）+ 振幅兜底，且显式标注降级。"""
    forecast = {"open": 32.12, "high": None, "low": None, "close": None,
                "amplitude": 0.93, "method": "closed"}
    out, reason = ifp.complete_forecast(forecast, {"last": None, "prev_close": 32.0})
    assert reason == "no_quote_fallback"
    assert out["high"] == pytest.approx(32.585, abs=0.001)
    assert out["low"] == pytest.approx(31.655, abs=0.001)
    assert out["close"] == pytest.approx(32.12, abs=0.001)
    assert "no_quote_fallback" in out["method"]
    # 不得使用实际 OHLC / 未来信息
    assert "actual" not in out


def test_complete_forecast_without_any_anchor_returns_none():
    out, reason = ifp.complete_forecast(
        {"open": None, "high": None, "low": None, "close": None},
        {"last": None, "prev_close": None})
    assert out is None and reason == "no_quote_no_anchor"


def test_record_snapshot_skips_row_without_quote_anchor():
    assert ifp.record_snapshot(
        stock_code="600623", trade_date="2026-10-16",
        dynamic={"session": "intraday", "last": None, "prev_close": None},
        dynamic_forecast={"open": None, "high": None, "low": None, "close": None},
        now=datetime(2026, 10, 16, 10, 5)) is False
    assert ifp.summary()["samples"] == 0
    assert ifp.stability()["rows"] == 0


def test_record_snapshot_writes_complete_row_when_quote_missing():
    assert ifp.record_snapshot(
        stock_code="600623", trade_date="2026-10-16",
        dynamic={"session": "intraday", "last": None, "prev_close": 32.0},
        dynamic_forecast={"open": 32.12, "high": None, "low": None, "close": None,
                          "amplitude": 0.93, "method": "closed"},
        now=datetime(2026, 10, 16, 10, 5)) is True
    conn = ifp._connect()
    try:
        row = conn.execute("SELECT dyn_high, dyn_low, dyn_close, method, last"
                           " FROM intraday_four_price").fetchone()
    finally:
        conn.close()
    assert all(row[i] is not None for i in range(3))
    assert "no_quote_fallback" in row[3]
    assert row[4] is None                      # 上游确实无最新价，如实留痕
    st = ifp.stability()
    assert st["data_loss_pct"] == 0.0         # 四价不缺失 → 不算数据丢失
    assert st["upstream_missing_rows"] == 1   # 但上游缺失被单独观测
    assert st["degraded_rows"] == 1


def test_complete_forecast_fills_missing_open_and_flags_fallback():
    """C-04：open 缺失也必须补齐并标注降级，不得原样放行半成品。"""
    out, reason = ifp.complete_forecast(
        {"open": None, "high": 52.0, "low": 49.0, "close": 50.0},
        {"last": 50.0})
    assert reason == "no_quote_fallback"
    assert out["open"] == 50.0
    assert "no_quote_fallback" in out["method"]


def test_complete_forecast_rejects_out_of_envelope_open():
    """C-04：四价齐全但 open 越出 [low, high] 时拒绝写入，不污染精度分母。"""
    out, reason = ifp.complete_forecast(
        {"open": 11.56, "high": 57.535, "low": 56.465, "close": 57.0},
        {"last": 57.0})
    assert out is None and reason == "ohlc_invalid"


def test_verified_rows_excludes_historical_out_of_envelope_samples():
    """C-06：历史 0930 越界/半成品行保留审计，但不进入精度分母。"""
    conn = ifp._connect()
    try:
        conn.execute(
            "INSERT INTO intraday_four_price"
            " (trade_date, checkpoint, stock_code, recorded_at, dyn_open, dyn_high,"
            "  dyn_low, dyn_close, actual_open, actual_high, actual_low, actual_close)"
            " VALUES ('2026-12-07', '0930', '688112', '2026-12-07T09:30:00',"
            "         11.56, 57.535, 56.465, 57.0, 56.5, 57.6, 56.2, 57.1),"
            "        ('2026-12-08', '0930', '600826', '2026-12-08T09:30:00',"
            "         NULL, 9.911, 8.109, 8.97, 8.2, 9.95, 8.0, 8.9),"
            "        ('2026-12-09', '1430', '600623', '2026-12-09T14:30:00',"
            "         7.91, 7.95, 7.72, 7.86, 7.91, 7.95, 7.72, 7.86)"
        )
        conn.commit()
    finally:
        conn.close()
    rows = ifp.verified_rows()
    assert len(rows) == 1 and rows[0]["stock_code"] == "600623"
    assert len(ifp.verified_rows(strict_quality=False)) == 3
    qs = ifp.quality_summary()
    assert qs["valid_samples"] == 1 and qs["excluded_samples"] == 2
    assert ifp.accuracy()["quality_filtered_rows"] == 2
