# -*- coding: utf-8 -*-
"""实时动态板块迭代的端到端接线回归：链路 → monitor → 台账。"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from src.services import intraday_four_price_ledger as ifp
from src.services import intraday_realtime_pipeline as p
from src.services.next_day_live_monitor import build_live_monitor

PRED = {
    "open": 38.57, "high": 42.45, "low": 36.52, "close": 42.17,
    "prev_close": 39.68, "target_date": "2026-12-14",
}
SH = ZoneInfo("Asia/Shanghai")
# 14:30 → 连续竞价进度 180/240 = 0.75，与 pipeline 的 progress 保持同源
NOW = datetime(2026, 12, 11, 14, 30, tzinfo=SH)


def _quote():
    return {
        "stock_code": "600519", "price": 40.57, "open": 38.57, "high": 41.80,
        "low": 38.26, "prev_close": 39.68, "vwap": 40.10,
        "volume": 123456, "amount": 5.0e8, "change_pct": 2.24,
        "market_phase": "intraday", "is_trading": True,
        "trade_date": "2026-12-11", "updated_at": "2026-12-11T14:30:00",
        "data_source": "eastmoney", "quote_age_ms": 3000, "progress": 0.75,
    }


def _bars(n: int = 40):
    return [{"open": 38 + i * 0.05, "high": 38.5 + i * 0.05,
             "low": 37.8 + i * 0.05, "close": 38.2 + i * 0.05,
             "volume": 10000 + i * 10} for i in range(n)]


def _realtime():
    return p.run_realtime_pipeline(
        quote={"last": 40.57, **_quote()}, prediction=PRED,
        daily_bars=_bars(), stock_code="600519",
        context={"market": {"index_change_pct": 1.1}},
    )


def test_without_realtime_monitor_output_stays_legacy_compatible():
    out = build_live_monitor(PRED, _quote())
    for key in ("engine", "technical_context", "forecast_context", "validation",
                "signal", "pipeline"):
        assert out[key] is None
    assert "factor_adjustment" not in out["dynamic_forecast"]
    assert "confidence" not in out["dynamic_forecast"]
    assert out["dynamic_forecast"]["method"] in ("remaining_vol", "closed", "last_only")


def test_realtime_adjustment_is_applied_and_contexts_are_exposed():
    rt = _realtime()
    legacy = build_live_monitor(PRED, _quote(), now=NOW)
    out = build_live_monitor(PRED, _quote(), realtime=rt, now=NOW)
    df = out["dynamic_forecast"]
    assert df["factor_adjustment"]["extent_scale"] == pytest.approx(
        rt["adjustment"]["extent_scale"], abs=1e-6)
    assert df["factor_adjustment"]["factor_derived"] is True
    assert 5.0 <= df["confidence"]["overall"] <= 95.0
    # 剩余波动空间按因子缩放（进度非 0 时 extent 应存在）
    if df["method"] == "remaining_vol":
        assert df["remaining_extent"] != legacy["dynamic_forecast"]["remaining_extent"] or \
            rt["adjustment"]["extent_scale"] == 1.0
    # OHLC 自洽（漂移修正后仍要成立）
    assert df["high"] >= max(df["open"], df["close"]) - 1e-6
    assert df["low"] <= min(df["open"], df["close"]) + 1e-6
    assert out["engine"]["incremental"] is True
    assert out["technical_context"]["available"] is True
    assert out["forecast_context"]["ensemble"]["available"] is True
    assert out["validation"]["standards"]["separate_criteria"] is True
    assert [s["key"] for s in out["pipeline"]["stages"]] == [
        "ingest", "features", "predict", "score", "validation", "risk", "emit"]


def test_pipeline_alerts_merge_into_warnings_without_duplicates():
    rt = _realtime()
    rt["alerts"] = [
        {"level": "warn", "code": "custom_risk", "text": "自定义预警"},
        {"level": "warn", "code": "custom_risk", "text": "重复预警"},
    ]
    out = build_live_monitor(PRED, _quote(), realtime=rt)
    codes = [w["code"] for w in out["warnings"]]
    assert codes.count("custom_risk") == 1
    assert len(codes) == len(set(codes))


@pytest.fixture()
def _ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("INTRADAY_FOURPRICE_LEDGER_PATH", str(tmp_path / "ifp.db"))
    monkeypatch.setenv("INTRADAY_FOURPRICE_LEDGER", "1")
    yield


def test_ledger_records_realtime_columns_and_exposes_accuracy(_ledger):
    rt = _realtime()
    dyn = {"session": "intraday", "session_progress": 0.8, "last": 40.57,
           "vwap": 40.10, "prev_close": 39.68, "change_pct": 2.24,
           "trade_date": "2026-12-11"}
    assert ifp.record_snapshot(
        stock_code="600519", trade_date="2026-12-11", dynamic=dyn,
        dynamic_forecast={"open": 38.57, "high": 41.80, "low": 38.26,
                          "close": 40.57, "remaining_extent": 0.5,
                          "amplitude": 3.54, "amplitude_source": "intraday",
                          "method": "remaining_vol"},
        realtime=rt, now=datetime(2026, 12, 11, 14, 35)) is True
    conn = ifp._connect()
    try:
        row = conn.execute(
            "SELECT factor_extent_scale, factor_close_drift_pct, pipeline_latency_ms,"
            " signal_action, risk_blocked, remaining_extent FROM intraday_four_price").fetchone()
    finally:
        conn.close()
    assert row[0] == pytest.approx(rt["adjustment"]["extent_scale"], abs=1e-3)
    assert row[2] is not None and row[2] < 1000.0
    assert row[3] == rt["signal"]["action"]
    # 回填实际值后精度 / 稳定性 / 迭代闭环可读
    conn = ifp._connect()
    try:
        conn.execute("UPDATE intraday_four_price SET actual_open=38.57, actual_high=41.90,"
                     " actual_low=38.20, actual_close=40.60")
        conn.commit()
    finally:
        conn.close()
    acc = ifp.accuracy()
    assert acc["samples"] == 1 and acc["close_mape_pct"] is not None
    st = ifp.stability()
    assert st["v2_rows"] == 1 and st["latency_ok"] is True
    assert st["v2_data_loss_pct"] == 0.0
    assert ifp.iterative_calibration()["applied"] is False   # 单样本不调参
