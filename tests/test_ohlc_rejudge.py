# -*- coding: utf-8 -*-
"""9:25 盘面重判（ohlc_rejudge）与实时动态接入的回归测试（纯计算，不触网）。"""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from src.services.ohlc_rejudge import (
    accumulation_evidence_from_analysis,
    atr_pct_from_bars,
    auction_evidence_from_service,
    confirm_open,
    prev_amplitude_pct_from_bars,
    prior_gate,
    rejudge_v1,
    roll_update,
)

SH = ZoneInfo("Asia/Shanghai")


# ---------------------------------------------------------------------------
# 开盘价确认
# ---------------------------------------------------------------------------

def test_confirm_open_accepts_fresh_quote_inside_limits():
    out = confirm_open(
        {"open": 50.15, "trade_date": "2026-12-29", "quote_age_ms": 12000},
        expected_trade_date="2026-12-29", limit_up=59.22, limit_down=39.48)
    assert out["confirmed"] is True
    assert out["open"] == pytest.approx(50.15)
    assert out["reasons"] == []


@pytest.mark.parametrize("quote, kwargs, failed_key", [
    ({}, {"expected_trade_date": "2026-12-29"}, "open_positive"),
    ({"open": 50.15, "trade_date": "2026-12-26"}, {"expected_trade_date": "2026-12-29"}, "trade_date_match"),
    ({"open": 50.15, "trade_date": "2026-12-29", "quote_age_ms": 120000}, {"expected_trade_date": "2026-12-29"}, "freshness"),
    ({"open": 61.0, "trade_date": "2026-12-29"}, {"expected_trade_date": "2026-12-29", "limit_up": 59.22, "limit_down": 39.48}, "price_limit"),
])
def test_confirm_open_rejects_invalid_open(quote, kwargs, failed_key):
    out = confirm_open(quote, **kwargs)
    assert out["confirmed"] is False
    failed = [c["key"] for c in out["checks"] if not c["passed"]]
    assert failed_key in failed


def test_confirm_open_rejects_missing_trade_date_when_expected():
    """给出期望交易日而行情无 trade_date 时不得默认通过（P0-2 收紧）。"""
    out = confirm_open(
        {"open": 50.15, "quote_age_ms": 5000},
        expected_trade_date="2026-12-29", limit_up=59.22, limit_down=39.48)
    assert out["confirmed"] is False
    failed = [c["key"] for c in out["checks"] if not c["passed"]]
    assert "trade_date_match" in failed
    assert any("缺少交易日" in r for r in out["reasons"])


def test_confirm_open_accepts_date_alias_and_skips_when_no_expected():
    alt = confirm_open(
        {"open": 50.15, "date": "2026-12-29", "quote_age_ms": 5000},
        expected_trade_date="2026-12-29")
    assert alt["confirmed"] is True
    no_expected = confirm_open({"open": 50.15, "quote_age_ms": 5000})
    assert no_expected["confirmed"] is True


# ---------------------------------------------------------------------------
# 先验失准门控
# ---------------------------------------------------------------------------

def test_prior_gate_fails_when_open_gap_exceeds_threshold():
    """688112 截图场景：预测开盘 48.35、实际开盘 50.15 → 偏差 3.72% ≥ 2.0%，先验失准。"""
    gate = prior_gate(open_price=50.15, pred_open=48.35, pred_high=50.29, pred_low=47.96)
    assert gate["status"] == "failed"
    assert gate["weight"] == 0.0
    assert gate["gap_err_pct"] == pytest.approx(3.72, abs=0.01)
    assert any("开盘偏差" in r for r in gate["reasons"])


def test_prior_gate_fails_when_recent_mape_is_high():
    gate = prior_gate(open_price=100.0, pred_open=100.0, recent_mape_pct=3.83)
    assert gate["status"] == "failed"
    assert gate["weight"] == 0.0
    assert any("MAPE" in r for r in gate["reasons"])


def test_prior_gate_passes_with_bounded_weight():
    gate = prior_gate(open_price=100.0, pred_open=99.9, recent_mape_pct=1.0)
    assert gate["status"] == "passed"
    assert gate["weight"] in (0.25, 0.5)
    # 权重随开盘偏差单调不增
    worse = prior_gate(open_price=100.0, pred_open=99.0, recent_mape_pct=1.0)
    assert worse["weight"] <= gate["weight"]


def test_prior_gate_unavailable_without_pred_open():
    gate = prior_gate(open_price=50.0, pred_open=None)
    assert gate["status"] == "unavailable"
    assert gate["weight"] == 0.0


# ---------------------------------------------------------------------------
# 9:25 重判 v1
# ---------------------------------------------------------------------------

def _base_kwargs(**overrides):
    data = dict(
        open_price=50.15, prev_close=49.35,
        pred_open=48.35, pred_high=50.29, pred_low=47.96, pred_close=49.28,
        atr_pct=2.5, prev_amplitude_pct=2.6,
        auction={"buy_pressure_ratio": 0.55, "phase2_ratio": 0.6,
                 "pattern": "neutral_auction", "pattern_type": "neutral",
                 "is_fallback": True},
        accumulation={"low": 36.34, "high": 41.10, "grade": "medium", "status": "active"},
        market=None,
        limit_up=59.22, limit_down=39.48, tick=0.01,
        data_quality={"quote_fresh": True, "auction_real": False,
                      "bid_ask_available": False, "fund_flow_available": False},
    )
    data.update(overrides)
    return data


def test_rejudge_v1_uses_realized_open_and_respects_ohlc_invariants():
    out = rejudge_v1(**_base_kwargs())
    assert out["available"] is True
    assert out["open_realized"] is True
    assert out["open"] == pytest.approx(50.15)
    assert out["high"] >= max(out["open"], out["close"])
    assert out["low"] <= min(out["open"], out["close"])
    assert out["limit_down"] <= out["low"] <= out["high"] <= out["limit_up"]
    # 所有价格按最小价位（0.01）对齐
    for key in ("open", "high", "low", "close"):
        assert round(out[key], 2) == pytest.approx(out[key])
    assert out["close_range_p50"][0] <= out["close"] <= out["close_range_p50"][1]
    assert out["close_range_p80"][0] <= out["close"] <= out["close_range_p80"][1]


def test_rejudge_v1_drops_stale_prior_to_reference_only():
    out = rejudge_v1(**_base_kwargs())
    assert out["gate"]["status"] == "failed"
    assert out["prior"]["used"] is False
    assert out["prior"]["weight"] == 0.0
    prior_contrib = [c for c in out["contributions"] if c["factor"] == "固定预测先验"][0]
    assert "仅对照" in prior_contrib["effect"]
    prior_ev = [e for e in out["evidence"] if e["key"] == "prior"][0]
    assert "仅作对照" in prior_ev["text"]


def test_rejudge_v1_proxy_auction_caps_confidence():
    out = rejudge_v1(**_base_kwargs())
    assert out["data_quality"]["auction"] == "proxy"
    assert out["confidence"] <= 0.60
    real = rejudge_v1(**_base_kwargs(auction={
        "buy_pressure_ratio": 0.62, "phase2_ratio": 0.75,
        "pattern": "steady_growth_auction", "pattern_type": "bullish",
        "is_fallback": False,
    }))
    assert real["data_quality"]["auction"] == "real"
    assert real["confidence"] <= 0.85
    assert real["confidence"] > out["confidence"]


def test_rejudge_v1_accumulation_position_changes_path_asymmetry():
    above = rejudge_v1(**_base_kwargs())
    none = rejudge_v1(**_base_kwargs(accumulation=None))
    # 开盘已上破吸筹区间：上沿占比放宽，同时收盘漂移收敛（不追高）
    assert above["archetype"]["up_frac"] > none["archetype"]["up_frac"]
    assert abs(above["archetype"]["drift_frac"]) <= abs(none["archetype"]["drift_frac"]) + 1e-9

    inside = rejudge_v1(**_base_kwargs(accumulation={"low": 49.0, "high": 52.0, "grade": "strong", "status": "active"}))
    # 开盘在吸筹区间内：下沿占比收紧、漂移向区间中枢回归（正向）
    assert inside["archetype"]["dn_frac"] < none["archetype"]["dn_frac"]
    assert inside["archetype"]["drift_frac"] > none["archetype"]["drift_frac"]

    below = rejudge_v1(**_base_kwargs(accumulation={"low": 55.0, "high": 60.0, "grade": "strong", "status": "active"}))
    assert below["archetype"]["dn_frac"] > none["archetype"]["dn_frac"]
    assert below["archetype"]["drift_frac"] < none["archetype"]["drift_frac"]


def test_rejudge_v1_prior_passed_only_pulls_high_low_within_bound():
    # 开盘偏差 0.1% → 门控通过；先验区间与重判值差异被 ≤25% 收缩
    kwargs = _base_kwargs(pred_open=50.10, pred_high=52.5, pred_low=48.0, pred_close=51.0)
    out = rejudge_v1(**kwargs)
    assert out["gate"]["status"] == "passed"
    assert out["prior"]["used"] is True
    no_prior = rejudge_v1(**{**kwargs, "pred_open": None})
    assert no_prior["prior"]["used"] is False
    # 先验区间更宽 → 通过门控后 H 被向上拉、L 被向下拉，但幅度有界（不会直接等于先验）
    assert out["high"] >= no_prior["high"] - 1e-9
    assert out["low"] <= no_prior["low"] + 1e-9
    assert out["high"] < 52.5 and out["low"] > 48.0


def test_rejudge_v1_is_deterministic_and_clamps_limits():
    a = rejudge_v1(**_base_kwargs(atr_pct=9.0, limit_up=52.0, limit_down=45.0))
    b = rejudge_v1(**_base_kwargs(atr_pct=9.0, limit_up=52.0, limit_down=45.0))
    assert a == b
    assert a["high"] <= 52.0 and a["low"] >= 45.0


def test_rejudge_v1_unavailable_without_open():
    out = rejudge_v1(**_base_kwargs(open_price=None))
    assert out["available"] is False
    assert out["reason"] == "open_unavailable"


# ---------------------------------------------------------------------------
# 盘中滚动
# ---------------------------------------------------------------------------

def test_roll_update_shrinks_remaining_and_never_shrinks_realized_extremes():
    base = rejudge_v1(**_base_kwargs())
    early = roll_update(base, last=50.6, realized_high=52.3, realized_low=49.15, progress=0.3)
    mid = roll_update(base, last=50.5, realized_high=52.3, realized_low=49.15, progress=0.6)
    late = roll_update(base, last=50.41, realized_high=52.3, realized_low=49.15, progress=0.99)

    for state in (early, mid, late):
        assert state["open"] == pytest.approx(50.15)  # 开盘价永远不变
        assert state["high"] >= 52.3
        assert state["low"] <= 49.15
        assert state["high"] >= max(state["open"], state["close"])
        assert state["low"] <= min(state["open"], state["close"])
    assert early["remaining_extent"] > mid["remaining_extent"] > late["remaining_extent"]
    assert late["close"] == pytest.approx(50.41, abs=0.02)
    assert late["confidence"] >= base["confidence"]


def test_roll_update_handles_empty_state():
    assert roll_update(None, last=10.0) == {}
    assert roll_update({"available": False}, last=10.0) == {"available": False}


# ---------------------------------------------------------------------------
# 证据映射辅助
# ---------------------------------------------------------------------------

def test_auction_evidence_from_service_marks_fallback_as_proxy_source():
    ev = auction_evidence_from_service({
        "pattern_code": "steady_growth_auction", "pattern_label": "量能稳增形态",
        "pattern_type": "bullish", "buy_pressure_ratio": 0.7, "phase2_ratio": 0.8,
        "is_fallback": True, "data_source": "realtime_quote",
    })
    assert ev["pattern_type"] == "bullish"
    assert ev["is_fallback"] is True
    # 服务对 quote 推算结果默认 is_fallback=False，但来源 realtime_quote 仍必须记为代理
    quote_derived = auction_evidence_from_service({
        "pattern_code": "neutral_auction", "pattern_type": "neutral",
        "is_fallback": False, "data_source": "realtime_quote",
    })
    assert quote_derived["is_fallback"] is True
    real_snapshot = auction_evidence_from_service({
        "pattern_code": "steady_growth_auction", "pattern_type": "bullish",
        "is_fallback": False, "data_source": "auction_snapshot",
    })
    assert real_snapshot["is_fallback"] is False
    assert auction_evidence_from_service(None) is None


def test_accumulation_evidence_from_analysis_reads_active_zone():
    ev = accumulation_evidence_from_analysis({
        "active_zone": {"low": 36.34, "high": 41.10, "grade": "medium", "status": "active"},
        "early_signal": None,
    }, provisional=True)
    assert ev["low"] == pytest.approx(36.34)
    assert ev["high"] == pytest.approx(41.10)
    assert ev["provisional"] is True
    assert accumulation_evidence_from_analysis({"active_zone": None}) is None


def test_atr_and_prev_amplitude_from_bars():
    bars = [
        {"date": "2026-12-25", "open": 10.0, "high": 10.5, "low": 9.8, "close": 10.2},
        {"date": "2026-12-26", "open": 10.2, "high": 10.6, "low": 10.0, "close": 10.4},
        {"date": "2026-12-29", "open": 10.4, "high": 11.0, "low": 10.3, "close": 10.8},
    ]
    atr = atr_pct_from_bars(bars, window=20)
    assert atr is not None and 0 < atr < 15
    amp = prev_amplitude_pct_from_bars(bars)
    # 最近一根振幅 = (11.0 - 10.3) / 前收 10.4
    assert amp == pytest.approx(6.731, abs=0.01)
    assert atr_pct_from_bars([]) is None
    assert prev_amplitude_pct_from_bars([bars[0]]) is None


# ---------------------------------------------------------------------------
# build_live_monitor 接入
# ---------------------------------------------------------------------------

PRED = {"open": 7.43, "high": 7.64, "low": 7.30, "close": 7.55,
        "prev_close": 7.53, "target_date": "2026-10-16"}


def _live(**overrides):
    data = {
        "open": 7.45, "price": 7.50, "high": 7.58, "low": 7.41, "prev_close": 7.53,
        "change_pct": -0.40, "market_phase": "intraday", "is_trading": True,
        "trade_date": "2026-10-16", "updated_at": datetime.now(timezone.utc).isoformat(),
        "data_source": "eastmoney", "stock_code": "600519",
    }
    data.update(overrides)
    return data


def test_build_live_monitor_without_rejudge_inputs_keeps_legacy_output():
    from src.services.next_day_live_monitor import build_live_monitor

    out = build_live_monitor(PRED, _live(), now=datetime(2026, 10, 16, 10, 30, tzinfo=SH))
    assert out["rejudge"] is None
    assert out["dynamic_forecast"].get("rejudge_applied") is None
    assert out["dynamic_forecast"]["method"] == "remaining_vol"


def test_build_live_monitor_applies_rejudge_and_drops_stale_prior():
    from src.services.next_day_live_monitor import build_live_monitor

    # 开盘 7.70 vs 预测开盘 7.43 → 偏差 3.6% ≥ 2.0%，先验失准
    out = build_live_monitor(
        PRED, _live(open=7.70, price=7.70, high=7.70, low=7.70, market_phase="premarket", is_trading=False),
        now=datetime(2026, 10, 16, 9, 25, tzinfo=SH),
        rejudge_inputs={
            "atr_pct": 2.2,
            "auction": {"buy_pressure_ratio": 0.5, "phase2_ratio": 0.6,
                        "pattern_type": "neutral", "is_fallback": True},
            "accumulation": None, "market": None,
            "data_quality": {"quote_fresh": True, "auction_real": False},
        },
    )
    rj = out["rejudge"]
    assert rj is not None and rj["available"] is True
    assert rj["open"] == pytest.approx(7.70)
    assert rj["gate"]["status"] == "failed"
    assert rj["prior"]["weight"] == 0.0
    forecast = out["dynamic_forecast"]
    assert forecast["rejudge_applied"] is True
    assert forecast["open"] == pytest.approx(7.70)
    assert forecast["high"] >= 7.70 and forecast["low"] <= 7.70
    assert forecast["amplitude_source"] == "rejudge"
    codes = {w["code"] for w in out["warnings"]}
    assert "prior_stale_rejudge" in codes


def test_build_live_monitor_skips_rejudge_when_trade_date_mismatch():
    from src.services.next_day_live_monitor import build_live_monitor

    out = build_live_monitor(
        PRED,
        _live(open=7.70, price=7.70, high=7.70, low=7.70, trade_date="2026-10-15",
              market_phase="premarket", is_trading=False),
        now=datetime(2026, 10, 16, 9, 25, tzinfo=SH),
        rejudge_inputs={"atr_pct": 2.2, "data_quality": {"quote_fresh": True}},
    )
    assert out["rejudge"] is None
    codes = {w["code"] for w in out["warnings"]}
    assert "open_unconfirmed" in codes
    assert out["dynamic_forecast"].get("rejudge_applied") is None


def test_build_live_monitor_skips_rejudge_when_quote_stale():
    from src.services.next_day_live_monitor import build_live_monitor

    out = build_live_monitor(
        PRED,
        _live(open=7.70, price=7.70, high=7.70, low=7.70,
              market_phase="premarket", is_trading=False,
              updated_at="2026-10-16T01:00:00+00:00"),
        now=datetime(2026, 10, 16, 9, 25, tzinfo=SH),
        rejudge_inputs={"atr_pct": 2.2, "data_quality": {"quote_fresh": True}},
    )
    assert out["rejudge"] is None
    codes = {w["code"] for w in out["warnings"]}
    assert "open_unconfirmed" in codes
    assert out["dynamic_forecast"].get("rejudge_applied") is None


def test_build_live_monitor_rejudge_closed_session_uses_actual_values():
    from src.services.next_day_live_monitor import build_live_monitor

    out = build_live_monitor(
        PRED, _live(open=7.70, price=7.80, high=7.90, low=7.60,
                    market_phase="postmarket", is_trading=False),
        now=datetime(2026, 10, 16, 15, 30, tzinfo=SH),
        rejudge_inputs={"atr_pct": 2.2, "data_quality": {"quote_fresh": True}},
    )
    rj = out["rejudge"]
    assert rj["closed"] is True
    assert rj["high"] == pytest.approx(7.90)
    assert rj["low"] == pytest.approx(7.60)
    assert rj["close"] == pytest.approx(7.80)
    # 已收盘时 dynamic_forecast 保持实际四价口径，不被估计覆盖
    assert out["dynamic_forecast"]["method"] == "closed"
    assert out["dynamic_forecast"]["high"] == pytest.approx(7.90)


def test_build_rejudge_inputs_assembles_evidence_from_cached_inputs(monkeypatch):
    """适配层只复用缓存日线与行情，不产生额外 IO；代理竞价被标为 proxy。"""
    from src.services import intraday_realtime_adapter as adapter

    bars = []
    for i in range(28):
        base = 9.0 + i * 0.05
        bars.append({
            "date": "2026-11-%02d" % (i + 1) if i < 30 else "2026-12-01",
            "open": base, "high": base + 0.25, "low": base - 0.15,
            "close": base + 0.05, "volume": 100000 + i * 1000,
            "amount": (base + 0.05) * (100000 + i * 1000),
        })
    monkeypatch.setattr(adapter, "daily_bars_for", lambda code: bars)
    out = adapter.build_rejudge_inputs(
        stock_code="600519",
        quote={"price": 10.5, "open": 10.2, "prev_close": 10.1, "high": 10.6,
               "low": 10.1, "volume": 100000, "amount": 1050000.0,
               "trade_date": "2026-12-29", "change_pct": 3.96,
               "volume_ratio": 1.2, "turnover_rate": 1.0,
               "updated_at": datetime.now(timezone.utc).isoformat()},
        item=None,
    )
    assert out is not None
    assert out["atr_pct"] is not None and out["atr_pct"] > 0
    assert out["prev_amplitude_pct"] is not None
    assert out["auction"] is not None
    assert out["auction"]["is_fallback"] is True
    assert out["data_quality"]["auction_real"] is False
    assert out["data_quality"]["quote_fresh"] is True


# ---------------------------------------------------------------------------
# 盘口 / 资金流 / 量能证据 / 校准参数 / 临时日线吸筹
# ---------------------------------------------------------------------------

def test_rejudge_v1_order_book_shifts_drift_and_marks_evidence():
    base = rejudge_v1(**_base_kwargs())
    bid_heavy = rejudge_v1(**_base_kwargs(
        order_book={"bid_volumes": [1000] * 5, "ask_volumes": [100] * 5}))
    ask_heavy = rejudge_v1(**_base_kwargs(
        order_book={"bid_volumes": [100] * 5, "ask_volumes": [1000] * 5}))
    assert bid_heavy["archetype"]["drift_frac"] > base["archetype"]["drift_frac"]
    assert ask_heavy["archetype"]["drift_frac"] < base["archetype"]["drift_frac"]
    ev = [e for e in bid_heavy["evidence"] if e["key"] == "order_book"][0]
    assert ev["level"] == "真实"
    assert bid_heavy["data_quality"]["order_book"] == "real"
    missing = [e for e in base["evidence"] if e["key"] == "order_book"][0]
    assert missing["level"] == "缺失"
    # 只有价格没有委托量时不能当作可用盘口
    prices_only = rejudge_v1(**_base_kwargs(
        order_book={"bid_prices": [10.0] * 5, "ask_prices": [10.1] * 5}))
    assert [e for e in prices_only["evidence"] if e["key"] == "order_book"][0]["level"] == "缺失"


def test_rejudge_v1_fund_flow_is_evidence_only():
    base = rejudge_v1(**_base_kwargs())
    ff = rejudge_v1(**_base_kwargs(fund_flow={"main_net_inflow": 5e7, "main_net_inflow_pct": 3.2}))
    assert (ff["high"], ff["low"], ff["close"]) == (base["high"], base["low"], base["close"])
    ev = [e for e in ff["evidence"] if e["key"] == "fund_flow"][0]
    assert ev["level"] == "真实" and "主力净流入" in ev["value"]
    assert ff["confidence"] >= base["confidence"]


def test_rejudge_v1_quote_profile_evidence_and_missing():
    out = rejudge_v1(**_base_kwargs(quote_profile={
        "last": 50.5, "vwap": 50.1, "volume_ratio": 1.3,
        "turnover_rate": 2.1, "change_pct": 2.3}))
    ev = [e for e in out["evidence"] if e["key"] == "quote_path"][0]
    assert ev["level"] == "真实" and "量比 1.30" in ev["value"]
    base = rejudge_v1(**_base_kwargs())
    assert [e for e in base["evidence"] if e["key"] == "quote_path"][0]["level"] == "缺失"


def test_rejudge_v1_params_scale_amplitude_with_bounds():
    base = rejudge_v1(**_base_kwargs())
    wider = rejudge_v1(**_base_kwargs(params={"amp_scale_by_gap": {"p1_p3": 1.25}}))
    assert wider["expected_amplitude_pct"] > base["expected_amplitude_pct"]
    clamped = rejudge_v1(**_base_kwargs(params={"amp_scale": 5.0}))
    assert clamped["expected_amplitude_pct"] <= base["expected_amplitude_pct"] * 1.3 + 0.01


def test_rejudge_v1_provisional_accumulation_marked_proxy_and_halved():
    base = rejudge_v1(**_base_kwargs())
    prov = rejudge_v1(**_base_kwargs(accumulation={
        "low": 36.34, "high": 41.10, "grade": "medium",
        "status": "active", "provisional": True}))
    ev = [e for e in prov["evidence"] if e["key"] == "accumulation"][0]
    assert ev["level"] == "代理"
    assert "更新中" in ev["value"]
    assert prov["archetype"]["up_frac"] < base["archetype"]["up_frac"]


def test_bench_rejudge_script_runs_and_builds_params():
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "bench_ohlc_rejudge_walkforward", root / "scripts" / "bench_ohlc_rejudge_walkforward.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    report = mod.run(
        data_dir=str(root / "data" / "quant_lab" / "bars"),
        codes=["600036"], max_steps=15, params=None, progress_every=0)
    assert report["steps"] > 0
    assert report["fixed_prior"]["close_mape_pct"] is not None
    assert report["rejudge"]["open_mape_pct"] < 0.05
    assert set(report["gate"]) >= {"passed", "failed", "unavailable"}
    params = mod.build_params(report)
    assert "amp_scale_by_gap" in params
    assert 0.8 <= params["amp_scale"] <= 1.3


# ---------------------------------------------------------------------------
# 隔夜外盘显式特征进入重判 market（P1-2）
# ---------------------------------------------------------------------------

def test_rejudge_v1_overnight_score_used_only_when_realtime_market_missing():
    detail = {
        "score": 0.6, "basis": "category_bias",
        "region_pct": {"us": 1.0, "hk": -0.5},
        "category_bias_pct": 0.9, "warnings": [],
    }
    only_overnight = rejudge_v1(**_base_kwargs(
        market={"overnight_score": 0.6, "overnight": detail}))
    assert only_overnight["overnight"]["used"] is True
    assert only_overnight["overnight"]["score"] == pytest.approx(0.6)
    assert only_overnight["overnight"]["level"] == "proxy"
    assert only_overnight["data_quality"]["overnight"] == "proxy"
    ov_ev = [e for e in only_overnight["evidence"] if e["key"] == "overnight"][0]
    assert ov_ev["level"] == "代理"
    assert "美股 +1.00%" in ov_ev["value"] and "港股 -0.50%" in ov_ev["value"]
    assert "类目偏置 +0.90%" in ov_ev["value"]
    market_ev = [e for e in only_overnight["evidence"] if e["key"] == "market"][0]
    assert market_ev["level"] == "代理" and "隔夜外盘后备" in market_ev["text"]
    contrib = [c for c in only_overnight["contributions"] if c["factor"] == "市场与板块"][0]
    assert "隔夜外盘后备" in contrib["detail"]

    no_market = rejudge_v1(**_base_kwargs())
    assert no_market["overnight"]["used"] is False
    assert no_market["overnight"]["available"] is False
    assert no_market["data_quality"]["overnight"] == "missing"
    assert [e for e in no_market["evidence"] if e["key"] == "overnight"][0]["level"] == "缺失"

    with_realtime = rejudge_v1(**_base_kwargs(
        market={"index_change_pct": 0.5, "change_pct": 1.0,
                "overnight_score": 0.6, "overnight": detail}))
    assert with_realtime["overnight"]["used"] is False
    assert with_realtime["overnight"]["score"] == pytest.approx(0.6)
    assert with_realtime["overnight"]["level"] == "real"
    market_ev2 = [e for e in with_realtime["evidence"] if e["key"] == "market"][0]
    assert market_ev2["level"] == "真实"
    assert "板块 0.6 / 大盘 0.4" in market_ev2["text"]
    ov_ev2 = [e for e in with_realtime["evidence"] if e["key"] == "overnight"][0]
    assert ov_ev2["level"] == "真实"
    assert "仅作背景证据" in ov_ev2["text"]


def test_build_rejudge_inputs_merges_overnight_market_patch(monkeypatch):
    from src.services import intraday_realtime_adapter as adapter
    from src.services.quant import category_impact_assessment as cia

    assessment = {
        "status": "ready",
        "generated_at": "2026-12-30T08:30:00",
        "target_date": "2026-12-30",
        "freshness": {"status": "ok", "reasons": [], "warnings": []},
        "source": {"pre_market": {
            "record_date": "2026-12-29",
            "index_details": {
                "SPX": {"code": "SPX", "change_pct": 0.8, "as_of": "2026-12-29",
                        "region": "us", "source": "yfinance"},
                "HSI": {"code": "HSI", "change_pct": -0.5, "as_of": "2026-12-29",
                        "region": "hk", "source": "yfinance"},
            },
            "indices": {"SPX": 0.8, "HSI": -0.5},
        }},
        "stock_categories": {"600519": "consumer"},
        "categories": {"consumer": {"category_code": "consumer", "bias_pct": 0.9,
                                    "direction": "up"}},
    }
    monkeypatch.setattr(adapter, "daily_bars_for", lambda code: [])
    monkeypatch.setattr(adapter, "build_context", lambda q, item: {"market": {}, "industry": {}})
    monkeypatch.setattr(cia, "load_fresh_assessment", lambda now=None: (assessment, ""))
    monkeypatch.setattr(cia, "bias_max_pct", lambda: 1.5)

    out = adapter.build_rejudge_inputs(
        stock_code="600519",
        quote={"price": 10.5, "open": 10.2, "prev_close": 10.1, "high": 10.6,
               "low": 10.1, "volume": 100000, "amount": 1050000.0,
               "trade_date": "2026-12-30", "change_pct": 3.96,
               "updated_at": datetime.now(timezone.utc).isoformat()},
        item=None,
    )

    assert out is not None
    assert out["overnight"]["available"] is True
    assert out["overnight"]["overnight_score"] == pytest.approx(0.6)
    assert out["market"]["overnight_score"] == pytest.approx(0.6)
    assert out["market"]["overnight"]["basis"] == "category_bias"
    assert out["data_quality"]["overnight_available"] is True

    # 重判消费该 market：只有隔夜分时，市场修正由隔夜后备提供
    rj = rejudge_v1(**_base_kwargs(market=out["market"]))
    assert rj["overnight"]["used"] is True
    assert rj["overnight"]["score"] == pytest.approx(0.6)
