# -*- coding: utf-8 -*-
"""2026-12-30 盘前错日快照事故的全链路回归（不触网）。

事故链：上游隔夜返回 12-29 收盘快照 → `_build_quote` 把 trade_date/updated_at
改写成 12-30 与 now、凌晨阶段误判 postmarket → OHLC 自洽检查放行 →
`_dynamic_four_price` 的 closed 分支把昨日 OHLC 当今日终值 →
`record_snapshot` 用 now 落进 12-30 的 0930 槽，污染精度分母。
本文件逐阶段钉住修复后的行为。
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from src.services import intraday_four_price_ledger as ifp
from src.services import kline_service
from src.services.intraday_realtime_pipeline import RealtimePipelineConfig, run_realtime_pipeline
from src.services.next_day_live_monitor import build_live_monitor, validate_snapshot_alignment
from src.services.trading_decision_assist import assess_daily_bar_gaps, build_decision_assist

SH = ZoneInfo("Asia/Shanghai")

PRED_688112 = {
    "open": 50.10, "high": 52.00, "low": 48.50, "close": 50.00,
    "prev_close": 50.41, "target_date": "2026-12-30", "stock_name": "信维通信",
}
# 12-29 的真实 OHLC（prev_close 49.35 是 12-28 收盘；OHLC 自身完全自洽）
STALE_LIVE = {
    "stock_code": "688112", "trade_date": "2026-12-30", "prev_close": 49.35,
    "open": 50.15, "high": 52.30, "low": 49.15, "price": 50.41,
    "market_phase": "postmarket", "is_trading": False,
    "updated_at": "2026-12-29T15:00:00", "data_source": "eastmoney",
}
AT_PREOPEN = datetime(2026, 12, 30, 2, 47, tzinfo=SH)


# --- 阶段 1：快照归属日 / 时段状态机 ---------------------------------------

def test_snapshot_date_prefers_provider_timestamp():
    q = SimpleNamespace(provider_timestamp="2026-12-29T07:00:00+00:00",
                        fetched_at="2026-12-30T00:00:57+08:00")
    day, stamp, provider, source = kline_service._snapshot_date_and_stamp(q, "postmarket")
    assert (day, source) == ("2026-12-29", "provider_timestamp")
    assert stamp.startswith("2026-12-29T15:00:00")
    assert provider == "2026-12-29T07:00:00+00:00"


def test_premarket_snapshot_belongs_to_previous_completed_session():
    q = SimpleNamespace(provider_timestamp=None, fetched_at="2026-12-30T02:47:37+08:00")
    day, stamp, provider, source = kline_service._snapshot_date_and_stamp(q, "premarket")
    assert day == "2026-12-29" and source == "effective_trading_date"
    assert provider is None and stamp.startswith("2026-12-30T02:47:37")


def test_intraday_snapshot_date_is_current_session():
    q = SimpleNamespace(provider_timestamp=None, fetched_at="2026-12-30T10:05:00+08:00")
    day, _, _, source = kline_service._snapshot_date_and_stamp(q, "intraday")
    assert (day, source) == ("2026-12-30", "intraday_clock")


def test_pre_open_cached_postmarket_is_corrected_to_premarket(monkeypatch):
    monkeypatch.setattr(kline_service, "_now_shanghai",
                        lambda: datetime(2026, 12, 30, 2, 47, tzinfo=SH))
    monkeypatch.setattr("src.market_phase_summary.extract_market_phase_summary",
                        lambda code: SimpleNamespace(phase="postmarket"))
    assert kline_service._get_market_phase("688112") == ("premarket", False)


# --- 阶段 2：OHLC 校验守卫 -------------------------------------------------

def test_alignment_detects_stale_prev_close_snapshot():
    out = validate_snapshot_alignment(STALE_LIVE, PRED_688112, now=AT_PREOPEN)
    assert out["aligned"] is False
    assert "anchor_mismatch" in out["flags"]
    assert out["anchor_diff_pct"] == pytest.approx(-2.103, abs=0.01)


def test_alignment_rejects_premarket_closed_claim():
    live = {**STALE_LIVE, "prev_close": 50.41, "market_phase": "premarket"}
    out = validate_snapshot_alignment(live, PRED_688112, now=AT_PREOPEN)
    assert out["aligned"] is False
    assert "premarket_closed_claim" in out["flags"]


def test_live_monitor_does_not_output_closed_four_price_for_stale_snapshot():
    out = build_live_monitor(PRED_688112, STALE_LIVE, now=AT_PREOPEN)
    dyn = out["dynamic"]
    assert dyn["quote_aligned"] is False
    assert dyn["session"] == "postmarket"
    assert out["dynamic_forecast"]["method"] != "closed"
    assert any(w["code"] in ("quote_anchor_mismatch", "quote_not_closed")
               for w in out["warnings"])
    assert out["compare"]["comparable"] is False


def test_live_monitor_date_mismatch_upgrades_different_session_warning():
    live = {**STALE_LIVE, "trade_date": "2026-12-29", "prev_close": 50.41}
    out = build_live_monitor(PRED_688112, live, now=AT_PREOPEN)
    assert out["dynamic"]["quote_aligned"] is False
    assert out["dynamic_forecast"]["method"] != "closed"
    warn = next(w for w in out["warnings"] if w["code"] == "different_session")
    assert warn["level"] == "warn"


def test_unavailable_quote_does_not_fabricate_trade_date_or_timestamp():
    """C-05：不可用占位不得伪造今日归属日/now 时间戳，伪装成新鲜行情。"""
    q = kline_service._unavailable_quote("688112", None)
    assert q.trade_date is None
    assert q.updated_at == ""
    assert q.quote_date_source == "unavailable"
    assert q.data_source == "unavailable"
    out = validate_snapshot_alignment(q.model_dump(), PRED_688112, now=AT_PREOPEN)
    assert out["aligned"] is False
    assert "quote_date_unknown" in out["flags"]


def test_alignment_rejects_quote_without_trade_date():
    live = {**STALE_LIVE, "trade_date": None, "prev_close": 50.41,
            "market_phase": "postmarket", "updated_at": "2026-12-30T17:00:00"}
    out = validate_snapshot_alignment(live, PRED_688112,
                                      now=datetime(2026, 12, 30, 19, 0, tzinfo=SH))
    assert out["aligned"] is False
    assert "quote_date_unknown" in out["flags"]


def test_alignment_rejects_premarket_postmarket_claim():
    live = {**STALE_LIVE, "trade_date": "2026-12-29", "prev_close": 50.41,
            "market_phase": "postmarket", "updated_at": "2026-12-29T15:00:00"}
    out = validate_snapshot_alignment(live, {"target_date": "2026-12-30"},
                                      now=AT_PREOPEN)
    assert out["aligned"] is False
    assert "premarket_closed_claim" in out["flags"]


def test_pooled_quote_recomputes_phase_and_date_instead_of_trusting_stale_payload(monkeypatch):
    """C-01：公共池残留昨夜 postmarket 时，池分支不得复现 12-30 错日事故。"""
    from src.services import stock_pool

    monkeypatch.setattr(kline_service, "_now_shanghai",
                        lambda: datetime(2026, 12, 30, 2, 47, tzinfo=SH))
    monkeypatch.setattr("src.market_phase_summary.extract_market_phase_summary",
                        lambda code: SimpleNamespace(phase="postmarket"))
    monkeypatch.setattr(stock_pool, "get_stock_readonly", lambda code: {
        "code": code, "name": "信维通信",
        "payload": {"price": 50.41, "open": 50.15, "high": 52.30, "low": 49.15,
                    "prev_close": 49.35, "market_phase": "postmarket",
                    "trade_date": "2026-12-30", "data_source": "eastmoney"},
        "data_ts": "2026-12-29T15:00:00+08:00",
    })
    monkeypatch.setattr(stock_pool, "pooled_quote_usable", lambda *a, **k: (True, 100.0))

    quote = kline_service._pooled_quote("688112")
    assert quote is not None
    assert quote.trade_date == "2026-12-29"
    assert quote.market_phase == "premarket"
    assert quote.updated_at.startswith("2026-12-29T15:00:00")
    assert quote.quote_date_source and quote.quote_date_source.startswith("pool:")
    pred = {**PRED_688112, "target_date": "2026-12-30"}
    mon = build_live_monitor(pred, quote.model_dump(), now=AT_PREOPEN)
    assert mon["dynamic"]["quote_aligned"] is False
    assert mon["dynamic_forecast"]["method"] != "closed"


def test_pooled_quote_usable_rejects_cross_day_closed_row():
    """C-01：隔夜残留的 postmarket 池行不能沿用 12h 收盘窗口。"""
    from src.services import stock_pool

    ref = datetime(2026, 12, 30, 2, 47, tzinfo=SH)
    payload = {"price": 50.41, "market_phase": "postmarket"}
    ok, _ = stock_pool.pooled_quote_usable(payload, "2026-12-29T15:00:00+08:00",
                                           now=ref, record=False)
    assert ok is False
    ok_same_day, _ = stock_pool.pooled_quote_usable(
        payload, "2026-12-30T17:00:00+08:00",
        now=datetime(2026, 12, 30, 19, 0, tzinfo=SH), record=False)
    assert ok_same_day is True


def test_pipeline_suppresses_signal_for_wrong_day_quote():
    quote = {
        "trade_date": "2026-12-29", "last": 50.41, "open": 50.15,
        "high": 52.30, "low": 49.15, "prev_close": 49.35,
        "updated_at": datetime.now(SH).replace(tzinfo=None).isoformat(),
    }
    out = run_realtime_pipeline(
        quote=quote, prediction={"target_date": "2026-12-30"},
        expected_trade_date="2026-12-30",
        stock_code="688112", config=RealtimePipelineConfig())
    assert out["stages"][0]["status"] == "failed"
    assert out["ingest_ok"] is False
    assert any(a["code"] == "quote_date_mismatch" for a in out["alerts"])
    assert out["signal"]["action"] == "observe"
    assert "quote_ingest" in out["risk"]["blocked_by"]
    assert out["adjustment"]["extent_scale"] == 1.0
    assert out["adjustment"]["close_drift_pct"] == 0.0


def test_pipeline_does_not_treat_next_session_prediction_as_date_mismatch():
    """正常盘中：固定预测目标日为下一交易日，不得被误判成错日行情。"""
    quote = {
        "trade_date": "2026-12-11", "updated_at": "2026-12-11T14:30:00",
        "last": 40.57, "open": 38.57, "high": 41.80, "low": 38.26,
        "prev_close": 39.68, "volume": 123456, "amount": 5.0e8,
        "market_phase": "intraday", "is_trading": True, "quote_age_ms": 3000,
    }
    out = run_realtime_pipeline(
        quote=quote, prediction={"target_date": "2026-12-14"},
        expected_trade_date="2026-12-11", stock_code="600519",
        config=RealtimePipelineConfig())
    assert out["ingest_ok"] is True
    assert out["stages"][0]["status"] == "ok"
    assert "quote_ingest" not in out["risk"]["blocked_by"]


def test_pipeline_blocks_wrong_day_quote_even_with_daily_bars():
    """C-03：错日行情即使叠加日线因子，也不得产出可执行信号或非中性修正。"""
    quote = {
        "trade_date": "2026-12-29", "updated_at": "2026-12-29T15:00:00",
        "last": 52.2, "open": 49.0, "high": 52.3, "low": 48.9,
        "prev_close": 49.35, "volume": 9000000, "amount": 460000000,
    }
    bars = [{"date": f"2026-12-{d:02d}", "open": 48 + d * 0.1,
             "high": 49 + d * 0.1, "low": 47 + d * 0.1,
             "close": 48 + d * 0.1, "volume": 1000000} for d in range(1, 29)]
    out = run_realtime_pipeline(
        quote=quote, prediction={"target_date": "2026-12-30"}, daily_bars=bars,
        expected_trade_date="2026-12-30",
        stock_code="688112", config=RealtimePipelineConfig())
    assert out["risk"]["passed"] is False
    assert "quote_ingest" in out["risk"]["blocked_by"]
    assert out["signal"]["action"] == "observe"
    assert out["signal"]["suppressed_by"] == ["quote_ingest"]
    assert out["adjustment"]["factor_derived"] is False


# --- 阶段 3：台账输出守卫与回填 ---------------------------------------------

@pytest.fixture
def isolated_ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("INTRADAY_FOURPRICE_LEDGER_PATH", str(tmp_path / "ifp.db"))
    monkeypatch.setenv("INTRADAY_FOURPRICE_LEDGER", "1")
    yield


def test_record_snapshot_rejects_unaligned_and_premarket_rows(isolated_ledger):
    dyn = {"trade_date": "2026-12-30", "session": "postmarket", "last": 50.41,
           "prev_close": 49.35, "quote_aligned": False,
           "alignment_flags": ["anchor_mismatch"], "updated_at": "2026-12-29T15:00:00"}
    forecast = {"open": 50.15, "high": 52.30, "low": 49.15, "close": 50.41}
    assert ifp.record_snapshot(stock_code="688112", trade_date="2026-12-30",
                               dynamic=dyn, dynamic_forecast=forecast,
                               now=AT_PREOPEN.replace(tzinfo=None)) is False
    assert ifp.summary()["samples"] == 0

    dyn_pre = {**dyn, "quote_aligned": True, "alignment_flags": [], "session": "premarket"}
    assert ifp.record_snapshot(stock_code="688112", trade_date="2026-12-30",
                               dynamic=dyn_pre, dynamic_forecast=forecast,
                               now=AT_PREOPEN.replace(tzinfo=None)) is False


def test_record_snapshot_uses_quote_time_for_checkpoint_and_top_level_session(isolated_ledger):
    dyn = {"last": 8.30, "prev_close": 8.27,
           "updated_at": "2026-10-16T14:35:00"}
    assert ifp.record_snapshot(
        stock_code="600623", trade_date="2026-10-16", dynamic=dyn,
        dynamic_forecast={"open": 8.30, "high": 8.40, "low": 8.20, "close": 8.31},
        session="intraday", now=datetime(2026, 10, 16, 18, 10)) is True
    conn = ifp._connect()
    try:
        row = conn.execute("SELECT checkpoint, session FROM intraday_four_price").fetchone()
    finally:
        conn.close()
    assert row == ("1430", "intraday")


def test_verify_day_backfills_from_warehouse_without_overwriting(isolated_ledger, monkeypatch):
    monkeypatch.setattr("src.services.kronos.next_day_ledger._connect", lambda *a, **k: None)
    ifp.record_snapshot(
        stock_code="600623", trade_date="2026-12-30",
        dynamic={"session": "intraday", "last": 7.86, "prev_close": 7.92},
        dynamic_forecast={"open": 7.91, "high": 7.95, "low": 7.72, "close": 7.86},
        now=datetime(2026, 12, 30, 14, 35))
    bars = {"600623": {"open": 7.91, "high": 7.95, "low": 7.72, "close": 7.86}}
    assert ifp.verify_day("2026-12-30", daily_bars=bars) == 1
    conn = ifp._connect()
    try:
        row = conn.execute("SELECT actual_open, actual_close FROM intraday_four_price").fetchone()
    finally:
        conn.close()
    assert row == (7.91, 7.86)
    assert ifp.verify_day("2026-12-30", daily_bars={
        "600623": {"open": 9.99, "high": 9.99, "low": 9.99, "close": 9.99}}) == 0


# --- 阶段 4：日线断档守卫 ---------------------------------------------------

def _bar(day: str, close: float) -> dict:
    return {"date": day, "open": close, "high": close + 0.1,
            "low": close - 0.1, "close": close, "volume": 1000.0}


def test_decision_assist_refuses_gapped_daily_bars():
    bars = [_bar("2026-12-24", 10.0), _bar("2026-12-25", 10.1),
            _bar("2026-12-28", 10.2), _bar("2026-12-30", 10.3)]
    gaps = assess_daily_bar_gaps(bars, expected_latest_date="2026-12-30")
    assert gaps["ok"] is False
    assert "2026-12-29" in gaps["internal_gaps"]

    out = build_decision_assist(bars, "688112", "short", expected_latest_date="2026-12-30")
    assert out["available"] is False
    assert out["actionable"] is False
    assert out["data_gaps"]["internal_gaps"] == ["2026-12-29"]


def test_gap_and_alignment_thresholds_share_single_source():
    """C-08：前收容差在缺口检查与快照对齐守卫中共用同一常量。"""
    from src.services.ohlc_gap import DEFAULT_ANCHOR_TOLERANCE_PCT, _EX_RIGHTS_TOLERANCE

    import inspect

    from src.services.ohlc_rejudge import confirm_open

    assert _EX_RIGHTS_TOLERANCE * 100 == DEFAULT_ANCHOR_TOLERANCE_PCT
    sig = inspect.signature(validate_snapshot_alignment)
    assert sig.parameters["anchor_tolerance_pct"].default == DEFAULT_ANCHOR_TOLERANCE_PCT
    # build_live_monitor 显式把 stale_after_seconds 透传给 confirm_open（见调用处）
    assert "stale_after_seconds" in inspect.signature(confirm_open).parameters
