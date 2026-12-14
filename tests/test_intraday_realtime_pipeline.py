# -*- coding: utf-8 -*-
"""全链路实时处理 + 校验/监控闭环回归（不触网、不落业务库）。"""
from __future__ import annotations

import pytest

from src.services import intraday_realtime_pipeline as p
from src.services.intraday_accuracy_monitor import (
    STANDARDS,
    aggregate,
    calibrate,
    evaluate_prediction,
    monitor_status,
    validation_standards,
    walk_forward_check,
)
from src.services.intraday_realtime_pipeline import RealtimePipelineConfig


def _quote(**over) -> dict:
    q = {
        "last": 40.57, "open": 38.57, "high": 41.80, "low": 38.26,
        "prev_close": 39.68, "vwap": 40.10, "volume": 123456,
        "amount": 5.0e8, "progress": 0.8, "trade_date": "2026-12-11",
        "updated_at": "2026-12-11T14:30:00", "quote_age_ms": 3000,
    }
    q.update(over)
    return q


def _bars(n: int = 40) -> list:
    return [{
        "open": 38 + i * 0.05, "high": 38.5 + i * 0.05,
        "low": 37.8 + i * 0.05, "close": 38.2 + i * 0.05,
        "volume": 10000 + i * 10,
    } for i in range(n)]


@pytest.fixture(autouse=True)
def _isolated_engines():
    p.reset_engines()
    yield
    p.reset_engines()


def test_pipeline_covers_all_seven_stages_within_latency_budget():
    out = p.run_realtime_pipeline(
        quote=_quote(), prediction={"close": 41.0, "prev_close": 39.68},
        daily_bars=_bars(), stock_code="600000",
    )
    assert out["success"] is True
    assert [s["key"] for s in out["stages"]] == [
        "ingest", "features", "predict", "score", "validation", "risk", "emit"]
    assert out["latency_ms"] < out["budget_ms"] <= 1000.0
    assert out["budget_ok"] is True
    assert out["engine"]["incremental"] is True
    assert out["engine"]["ml_active"] is False
    assert out["adjustment"]["factor_derived"] is True
    assert 0.70 <= out["adjustment"]["extent_scale"] <= 1.60
    assert -0.8 <= out["adjustment"]["close_drift_pct"] <= 0.8
    assert all(s["latency_ms"] < 1000 for s in out["stages"])


def test_ml_hook_is_gated_by_oos_threshold_and_capped_weight():
    def ml(_snap, _q):
        return 1.0

    weak = p.run_realtime_pipeline(
        quote=_quote(), daily_bars=_bars(), stock_code="600001",
        config=RealtimePipelineConfig(ml_oos_auc=0.55), ml_score_fn=ml)
    assert weak["engine"]["ml_active"] is False
    strong = p.run_realtime_pipeline(
        quote=_quote(), daily_bars=_bars(), stock_code="600001",
        config=RealtimePipelineConfig(ml_oos_auc=0.72), ml_score_fn=ml)
    assert strong["engine"]["ml_active"] is True
    # 权重上限 0.15 → 漂移增量最多 0.15*0.8=0.12%，且总量仍受 ±0.8% 硬边界
    assert abs(strong["adjustment"]["close_drift_pct"]) <= 0.8


def test_risk_filter_suppresses_signal_on_news_event():
    out = p.run_realtime_pipeline(
        quote=_quote(), daily_bars=_bars(), stock_code="600002",
        context={"news": {"has_announcement": True}},
    )
    assert out["risk"]["passed"] is False
    assert "news_window" in out["risk"]["blocked_by"]
    assert out["signal"]["action"] == "observe"
    assert out["signal"]["is_order_instruction"] is False
    assert any(a["code"] == "news_event_window" for a in out["alerts"])


def test_engine_is_reused_per_code_and_weights_change_adjustment():
    assert p.engine_for("600003") is p.engine_for("600003")
    base = p.run_realtime_pipeline(quote=_quote(), daily_bars=_bars(), stock_code="600004")
    tuned = p.run_realtime_pipeline(
        quote=_quote(), daily_bars=_bars(), stock_code="600004",
        config=RealtimePipelineConfig(factor_weights={"intraday_momentum": 0.1}))
    assert tuned["adjustment"]["extent_scale"] != base["adjustment"]["extent_scale"] or \
        tuned["adjustment"]["close_drift_pct"] != base["adjustment"]["close_drift_pct"]


def test_validation_distinguishes_backtest_from_live_criteria():
    out = p.run_realtime_pipeline(quote=_quote(), daily_bars=_bars(), stock_code="600005")
    v = out["validation"]
    assert v["mode"] == "live"
    assert v["standards"]["separate_criteria"] is True
    assert v["standards"]["backtest_effective"]["walk_forward_no_lookahead"] is True
    assert v["standards"]["live_effective"]["requires_backtest_effective"] is True
    assert v["monitor"]["latency"]["budget_ms"] == 1000.0


# ---------------------------------------------------------------------------
# 校验 / 监控层
# ---------------------------------------------------------------------------

def _sample(offset: float = 0.0):
    pred = {"open": 10.0 + offset, "high": 10.8 + offset,
            "low": 9.4 + offset, "close": 10.3 + offset}
    actual = {"open": 10.05, "high": 10.75, "low": 9.45, "close": 10.25}
    return evaluate_prediction(pred, actual, prev_close=10.0)


def test_evaluate_prediction_reports_per_price_deviation_and_baseline():
    e = _sample()
    assert e["by_price"]["high"]["ape_pct"] == pytest.approx(0.465, abs=0.02)
    assert e["envelope_ok"] is True
    assert e["direction_hit"] is True
    assert e["baseline_ape_pct"] == pytest.approx(2.439, abs=0.01)
    assert e["last_hit"] is True


def test_aggregate_and_calibrate_respect_min_sample_and_bounds():
    assert calibrate([_sample()] * 5)["applied"] is False
    samples = [_sample(i * 0.001) for i in range(STANDARDS.calibration_min_samples)]
    agg = aggregate(samples)
    assert agg["samples"] == STANDARDS.calibration_min_samples
    assert agg["baseline_margin_pct"] > 0
    out = calibrate(samples, current={"extent_scale": 1.2, "w_ma_confirmation": 1.4})
    assert out["applied"] is True
    assert 0.70 <= out["parameters"]["extent_scale"] <= 1.60
    # 权重只向 1.0 收缩，不放大
    assert out["weights"]["w_ma_confirmation"] < 1.4


def test_monitor_status_latency_is_tristate_and_live_requires_backtest():
    none = monitor_status(latencies_ms=[], requests=10)
    assert none["latency"]["ok"] is None          # 未观测，不是「不达标」
    assert none["validation"]["live_effective"] is False
    good = {"samples": 1000, "mape_pct": 1.5, "standards_met": True}
    ok = monitor_status(
        latencies_ms=[10, 20, 30], requests=1000, failures=0,
        missing_quotes=0, compute_errors=0, trading_days=30,
        backtest_aggregate=good, live_aggregate=dict(good, mape_pct=1.6))
    assert ok["latency"]["ok"] is True
    assert ok["stability"]["availability_pct"] >= 99.9
    assert ok["validation"]["backtest_effective"] is True
    assert ok["validation"]["live_effective"] is True
    assert ok["validation"]["mape_drift_pp"] == pytest.approx(0.1, abs=0.01)
    drifted = monitor_status(
        latencies_ms=[10, 20, 30], requests=1000, trading_days=30,
        backtest_aggregate=good, live_aggregate=dict(good, mape_pct=3.5))
    assert drifted["validation"]["live_effective"] is False   # 回测-实盘偏差超容忍带


def test_walk_forward_check_has_no_lookahead_and_matches_aggregate():
    rows = [{"predicted": {"open": 10, "high": 10.8, "low": 9.4, "close": 10.3},
             "actual": {"open": 10.05, "high": 10.75, "low": 9.45, "close": 10.25},
             "prev_close": 10.0}] * 10
    out = walk_forward_check(rows)
    assert out["samples"] == 10
    assert out["high_low_mape_pct"] is not None
    assert out["baseline_margin_pct"] > 0
    assert validation_standards()["separate_criteria"] is True


def test_monitor_status_stability_scope_separates_baseline_and_current():
    """门槛不变，但历史基线与当前链路分开归因；样本不足返回三态 None。"""
    good = {"samples": 1000, "mape_pct": 1.5, "standards_met": True}
    base = dict(latencies_ms=[10, 20, 30], requests=1000, failures=0,
                missing_quotes=5, compute_errors=0, trading_days=30,
                backtest_aggregate=good, live_aggregate=dict(good, mape_pct=1.6))
    legacy = monitor_status(**base)
    assert legacy["stability"]["scope"] == "historical_baseline"
    assert legacy["stability"]["ok"] is False          # 0.5% 数据丢失超 0.1% 门槛
    scoped = monitor_status(
        **base, stability_scope={"rows": 500, "data_loss_pct": 0.0,
                                 "compute_error_pct": 0.0, "availability_pct": 100.0})
    st = scoped["stability"]
    assert st["scope"] == "current_link_v2" and st["scope_samples"] == 500
    assert st["baseline_data_loss_pct"] == pytest.approx(0.5)   # 基线如实保留
    assert st["scope_data_loss_pct"] == 0.0
    assert st["ok"] is True                            # 门槛未放宽，只是归因正确
    assert scoped["validation"]["live_effective"] is True
    # 样本不足：未观测，且不得判为实盘有效
    few = monitor_status(
        **base, stability_scope={"rows": 3, "data_loss_pct": 0.0,
                                 "compute_error_pct": 0.0, "availability_pct": 100.0})
    assert few["stability"]["ok"] is None
    assert few["validation"]["live_effective"] is False
    # scope 达标但当前链路自身有计算异常 → 仍不达标
    bad = monitor_status(
        **base, stability_scope={"rows": 500, "data_loss_pct": 0.0,
                                 "compute_error_pct": 0.5, "availability_pct": 100.0})
    assert bad["stability"]["ok"] is False
