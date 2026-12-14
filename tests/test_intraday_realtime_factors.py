# -*- coding: utf-8 -*-
"""日内实时因子层回归：五大类既有因子 + 日内衍生 + 增量计算 + 市场适配。"""
from __future__ import annotations

from src.services import intraday_realtime_factors as f


def _bars(n: int = 40) -> list:
    return [{
        "open": 38 + i * 0.05, "high": 38.5 + i * 0.05,
        "low": 37.8 + i * 0.05, "close": 38.2 + i * 0.05,
        "volume": 10000 + i * 10,
    } for i in range(n)]


def _tick(**over) -> dict:
    base = {
        "last": 40.57, "open": 38.57, "high": 41.80, "low": 38.26,
        "prev_close": 39.68, "vwap": 40.10, "volume": 123456,
        "amount": 5.0e8, "progress": 0.8, "updated_at": "2026-12-11T14:30:00",
    }
    base.update(over)
    return base


def test_five_categories_and_intraday_derivatives_are_all_present():
    snap = f.compute_intraday_factors(_tick(), daily_bars=_bars())
    assert snap["available"] is True
    assert set(snap["categories"]) == {"ma", "bollinger", "volume", "candle", "trend"}
    assert set(snap["intraday"]) == {"ma", "bollinger", "volume", "candle", "trend"}
    # 每类日内衍生都要有可读数值，且复用既有日线因子（唯一真源）
    assert snap["categories"]["ma"]["values"]["ma5"] is not None
    assert snap["intraday"]["ma"]["price_vs_ma5_pct"] is not None
    assert snap["intraday"]["bollinger"]["day_range_position"] is not None
    assert snap["intraday"]["volume"]["projected_ratio_5d"] is not None
    assert snap["intraday"]["candle"]["body_pct"] is not None
    assert snap["intraday"]["trend"]["momentum_from_open_pct"] is not None
    assert snap["daily_available"] is True
    assert set(snap["dimension_hints"]) == {"trend", "momentum", "volume", "volatility"}


def test_bias_is_bounded_and_contributions_cover_five_categories():
    snap = f.compute_intraday_factors(_tick(), daily_bars=_bars())
    bias = snap["bias"]
    assert f.EXTENT_SCALE_BOUNDS[0] <= bias["extent_scale"] <= f.EXTENT_SCALE_BOUNDS[1]
    assert f.CLOSE_DRIFT_BOUNDS[0] <= bias["close_drift_pct"] <= f.CLOSE_DRIFT_BOUNDS[1]
    assert f.CONFIDENCE_DELTA_BOUNDS[0] <= bias["confidence_delta"] <= f.CONFIDENCE_DELTA_BOUNDS[1]
    cats = {c["category"] for c in snap["contributions"]}
    assert {"ma", "bollinger", "volume", "candle", "trend", "context"} <= cats
    for item in snap["contributions"]:
        assert -2.0 <= item["contribution"] <= 2.0
        assert item["detail"]


def test_missing_data_degrades_neutrally_without_raising():
    snap = f.compute_intraday_factors({"last": 10.0})
    assert snap["available"] is True
    assert snap["daily_available"] is False
    assert snap["bias"]["extent_scale"] >= f.EXTENT_SCALE_BOUNDS[0]
    assert snap["market_adaptation"]["available"] is False
    assert "fundamental_missing" in snap["market_adaptation"]["flags"]
    assert f.compute_intraday_factors(None)["available"] is False


def test_market_adaptation_only_adjusts_volatility_and_confidence_never_price():
    ctx = {
        "market": {"index_change_pct": -2.4, "regime": "risk_off"},
        "industry": {"change_pct": -3.5},
        "fundamental": {"st_risk": True},
        "news": {"has_announcement": True, "sentiment": -0.7},
        "liquidity": {"amount_yi": 0.1, "bid_ask_spread_pct": 1.2},
    }
    base = f.compute_intraday_factors(_tick(), daily_bars=_bars())
    adapted = f.compute_intraday_factors(_tick(), daily_bars=_bars(), context=ctx)
    ma = adapted["market_adaptation"]
    assert ma["risk_switches"]["suppress_signal"] is True
    assert ma["confidence_discount"] > 0
    assert 0.75 <= ma["volatility_multiplier"] <= 1.45
    assert "news_event_window" in ma["flags"]
    assert "liquidity_thin" in ma["flags"]
    # 不可量化因子只调制波动与置信度：五类日内衍生特征本身不被改写
    assert adapted["intraday"]["trend"] == base["intraday"]["trend"]
    assert adapted["intraday"]["candle"] == base["intraday"]["candle"]


def test_incremental_engine_merges_same_minute_and_rejects_outliers():
    eng = f.IntradayFactorEngine(outlier_pct=8.0)
    eng.set_daily_bars(_bars(), "2026-12-11")
    tick = _tick()
    assert eng.update(tick) is True
    assert eng.update(dict(tick, last=40.60)) is True
    snap = eng.snapshot(tick, progress=0.8)
    assert snap["engine"]["buckets"] == 1        # 同分钟覆盖，不重放历史
    assert snap["engine"]["ticks_seen"] == 2
    assert snap["engine"]["incremental"] is True
    assert snap["engine"]["daily_cached"] is True
    assert eng.update(dict(tick, last=99.0)) is False   # 跳变 >8% 拒绝
    assert eng.snapshot(tick)["engine"]["rejected_ticks"] == 1
    # 同交易日重复设置日线不重算
    eng.set_daily_bars(_bars(20), "2026-12-11")
    assert eng.snapshot(tick)["engine"]["daily_date"] == "2026-12-11"


def test_engine_compute_is_well_within_latency_budget():
    eng = f.IntradayFactorEngine()
    eng.set_daily_bars(_bars(), "2026-12-11")
    tick = _tick()
    for _ in range(200):
        eng.update(tick)
        snap = eng.snapshot(tick, progress=0.8)
    assert snap["engine"]["compute_ms"] < 1000.0
    assert snap["compute_ms"] < 1000.0


def test_frontend_context_contracts_are_produced():
    snap = f.compute_intraday_factors(_tick(), daily_bars=_bars(),
                                      context={"market": {"index_change_pct": 1.2}})
    tc = f.build_technical_context(snap, as_of="2026-12-11T14:30:00")
    assert tc["available"] is True and tc["source"] == "intraday_realtime_factors"
    assert 0.05 <= tc["confidence"] <= 0.95
    assert isinstance(tc["signals"], list)
    assert 0.7 <= tc["calibration"]["amplitude_multiplier"] <= 1.6
    fc = f.build_forecast_context(snap, prediction={"close": 41.0, "prev_close": 39.68})
    ens = fc["ensemble"]
    assert ens["available"] is True
    assert set(ens["weights"]) == {"prior", "technical", "industry", "market", "path"}
    assert [e["key"] for e in ens["evidence"]] == list(ens["weights"])
    assert ens["regime"] in ("risk_on", "risk_off", "mixed")
    assert fc["technical"]["available"] is True
    assert isinstance(fc["contributions"], list)
