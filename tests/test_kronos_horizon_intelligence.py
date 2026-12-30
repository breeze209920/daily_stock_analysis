# -*- coding: utf-8 -*-
"""周期增强层的确定性单元测试。"""

from __future__ import annotations

from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
import pytest

from src.services.kronos.horizon_intelligence import (
    adaptive_band_scale,
    build_data_freshness,
    build_horizon_forecasts,
    calibrate_confidence,
    enrich_summary,
    recommended_inference_params,
    resolve_horizon_profile,
    weighted_bull_bear,
)


@pytest.fixture(autouse=True)
def _neutral_horizon_calibration(tmp_path, monkeypatch):
    """周期智能层的基础单测使用无历史校正的中性环境。"""
    from src.services.kronos import horizon_calibration

    monkeypatch.setenv(
        "KRONOS_HORIZON_CALIBRATION_FILE",
        str(tmp_path / "missing-calibration.json"),
    )
    horizon_calibration.clear_cache()
    yield
    horizon_calibration.clear_cache()


def _pred_df(rows: int = 7) -> pd.DataFrame:
    closes = np.array([10.20, 10.28, 10.35, 10.30, 10.42, 10.48, 10.55])[:rows]
    opens = closes - 0.08
    return pd.DataFrame(
        {
            "open": opens,
            "high": closes + 0.06,
            "low": opens - 0.05,
            "close": closes,
            "volume": np.linspace(1000, 1800, rows),
        }
    )


def test_horizon_profiles_are_distinct_and_recommend_parameters() -> None:
    profiles = [resolve_horizon_profile(h) for h in (3, 5, 7)]
    assert [profile.label for profile in profiles] == ["3日", "5日", "7日"]
    assert len({profile.sample_count for profile in profiles}) >= 2
    assert profiles[0].band_scale < profiles[1].band_scale < profiles[2].band_scale

    params = recommended_inference_params(5)
    assert params["predLen"] == 5
    assert params["lookback"] == 240
    assert params["sampleCount"] == 5


def test_weighted_bull_bear_uses_entity_and_volume_strength() -> None:
    result = weighted_bull_bear(_pred_df(3))
    assert result["bull_score"] > result["bear_score"]
    assert result["bull_bear_ratio"] > 50

    flat = pd.DataFrame(
        {
            "open": [10.0, 10.0],
            "high": [10.0, 10.0],
            "low": [10.0, 10.0],
            "close": [10.0, 10.0],
            "volume": [1000, 1000],
        }
    )
    neutral = weighted_bull_bear(flat)
    assert neutral["bull_bear_ratio"] == 50.0
    assert neutral["neutral_count"] == 2


def test_confidence_calibration_is_monotonic_in_evidence() -> None:
    strong, strong_parts = calibrate_confidence(
        raw_confidence=80,
        pred_len=3,
        up_ratio=72,
        dispersion_pct=1.5,
        sample_count=5,
        consensus_score=75,
        data_quality_score=100,
        direction="up",
    )
    weak, weak_parts = calibrate_confidence(
        raw_confidence=80,
        pred_len=3,
        up_ratio=54,
        dispersion_pct=8.5,
        sample_count=1,
        consensus_score=35,
        data_quality_score=55,
        direction="range",
    )
    assert strong > weak
    assert strong_parts["evidence_score"] > weak_parts["evidence_score"]
    assert weak <= 55.0


def test_adaptive_band_scale_tightens_on_strong_evidence_and_widens_on_weak() -> None:
    tight = adaptive_band_scale(
        pred_len=3,
        confidence=78,
        dispersion_pct=1.2,
        consensus_score=72,
    )
    wide = adaptive_band_scale(
        pred_len=3,
        confidence=45,
        dispersion_pct=7.5,
        consensus_score=35,
    )
    assert tight < resolve_horizon_profile(3).band_scale
    assert wide > resolve_horizon_profile(3).band_scale


def test_horizon_forecasts_include_3_5_7_day_cycles() -> None:
    pred = _pred_df(7)
    samples = np.vstack(
        [
            pred["close"].to_numpy(dtype=float) * factor
            for factor in (0.985, 1.0, 1.015, 1.025, 1.03)
        ]
    )
    forecasts = build_horizon_forecasts(
        last_close=10.0,
        pred_df=pred,
        samples_close=samples,
        base_confidence=70,
    )
    assert set(forecasts) == {"1d", "3d", "5d", "7d"}
    assert forecasts["3d"]["pred_close"] == pred["close"].iloc[2]
    assert forecasts["3d"]["confidence"] > forecasts["7d"]["confidence"]
    assert forecasts["7d"]["interval_low"] <= forecasts["7d"]["interval_high"]


def test_horizon_forecasts_respect_compounded_price_limit_boundary() -> None:
    pred = _pred_df(7)
    samples = np.vstack(
        [
            pred["close"].to_numpy(dtype=float) * factor
            for factor in (0.05, 0.8, 1.0, 1.4, 8.0)
        ]
    )
    forecasts = build_horizon_forecasts(
        last_close=27.0,
        pred_df=pred,
        samples_close=samples,
        base_confidence=70,
        limit_rate=0.10,
        volatility_pct=18.0,
    )

    assert forecasts["1d"]["interval_low"] >= 24.30
    assert forecasts["1d"]["interval_high"] <= 29.70
    assert forecasts["3d"]["interval_low"] == pytest.approx(27.0 * 0.9 ** 3, abs=1e-4)
    assert forecasts["3d"]["interval_high"] == pytest.approx(27.0 * 1.1 ** 3, abs=1e-4)


def test_horizon_forecasts_compound_each_target_dates_effective_rule(monkeypatch) -> None:
    pred = _pred_df(7)
    dates = pd.date_range("2026-12-28", periods=7, freq="B")
    pred.index = dates
    samples = np.vstack(
        [pred["close"].to_numpy(dtype=float) * factor for factor in (0.05, 0.8, 1.0, 1.4, 8.0)]
    )
    daily_rates = {
        dates[0]: 0.10,
        dates[1]: 0.20,
        dates[2]: 0.20,
        dates[3]: 0.15,
        dates[4]: 0.15,
        dates[5]: 0.15,
        dates[6]: 0.15,
    }
    calls = []
    from src.services.kronos import horizon_calibration

    monkeypatch.setattr(
        horizon_calibration,
        "get_correction",
        lambda *args, **kwargs: {
            "band_multiplier": 2.0,
            "bias_correction_pct": 0.0,
            "confidence_factor": 1.0,
        },
    )

    def resolve_daily_rate(**kwargs):
        calls.append(kwargs)
        return daily_rates[pd.Timestamp(kwargs["target_date"])]

    monkeypatch.setattr(
        "src.services.kronos.service._effective_prediction_limit_rate_for_date",
        resolve_daily_rate,
    )

    forecasts = build_horizon_forecasts(
        last_close=27.0,
        pred_df=pred,
        samples_close=samples,
        base_confidence=70,
        stock_code="600000",
        stock_name="ST 测试股",
        limit_rate=0.10,
        volatility_pct=0.0,
    )

    assert forecasts["3d"]["interval_low"] == pytest.approx(27.0 * 0.9 * 0.8 * 0.8, abs=1e-4)
    assert forecasts["3d"]["interval_high"] == pytest.approx(27.0 * 1.1 * 1.2 * 1.2, abs=1e-4)
    assert {call["target_date"] for call in calls} == set(dates)
    assert all(call["stock_name"] == "ST 测试股" for call in calls)


def test_horizon_forecast_ohlc_contains_bias_corrected_limited_close(monkeypatch) -> None:
    from src.services.kronos import horizon_calibration

    pred = pd.DataFrame(
        {
            "open": [100.2],
            "high": [101.0],
            "low": [99.5],
            "close": [100.8],
            "volume": [1000.0],
        },
        index=pd.to_datetime(["2026-12-28"]),
    )
    monkeypatch.setattr(
        horizon_calibration,
        "get_correction",
        lambda *args, **kwargs: {
            "band_multiplier": 1.0,
            "bias_correction_pct": 10.0,
            "confidence_factor": 1.0,
        },
    )
    monkeypatch.setattr(
        "src.services.kronos.service._effective_prediction_limit_rate_for_date",
        lambda **kwargs: 0.05,
    )

    forecast = build_horizon_forecasts(
        last_close=100.0,
        pred_df=pred,
        samples_close=None,
        base_confidence=60.0,
        stock_code="600000",
        limit_rate=0.10,
    )["1d"]
    legacy_forecast = build_horizon_forecasts(
        last_close=100.0,
        pred_df=pred,
        samples_close=None,
        base_confidence=60.0,
        limit_rate=0.05,
    )["1d"]

    for result in (forecast, legacy_forecast):
        assert result["pred_close"] == pytest.approx(105.0)
        assert result["pred_high"] >= max(result["pred_close"], pred["open"].max())
        assert result["pred_low"] <= min(result["pred_close"], pred["open"].min())
        assert result["pred_high"] <= 105.0

    invalid_date_pred = pred.copy()
    invalid_date_pred.index = ["not-a-date"]
    monkeypatch.setattr(
        "src.services.kronos.service._effective_prediction_limit_rate_for_date",
        lambda **kwargs: pytest.fail("invalid target date must not resolve a guessed rate"),
    )
    invalid_date_forecast = build_horizon_forecasts(
        last_close=100.0,
        pred_df=invalid_date_pred,
        samples_close=None,
        base_confidence=60.0,
        stock_code="600000",
        limit_rate=0.05,
        volatility_pct=0.0,
    )["1d"]
    assert invalid_date_forecast["pred_close"] == pytest.approx(110.88)
    assert invalid_date_forecast["pred_high"] >= invalid_date_forecast["pred_close"]


def test_data_freshness_reports_lag_and_switching(monkeypatch) -> None:
    monkeypatch.setattr(
        "src.core.trading_calendar.get_effective_trading_date",
        lambda market: date(2026, 9, 28),
    )
    freshness = build_data_freshness(
        as_of_date="2026-09-24",
        market="cn",
        generated_at=datetime(2026, 9, 27, 12, 23, tzinfo=timezone.utc),
    )
    assert freshness["effective_trading_date"] == "2026-09-28"
    assert freshness["lag_trading_days"] == 2
    assert freshness["is_stale"] is True
    assert freshness["switched_to_next_trading_day"] is True


def test_anchor_unfinished_today_marks_only_when_anchor_is_today_intraday(monkeypatch) -> None:
    """锚点=「今天」且今天未收盘 → 标记 anchor_unfinished_today（前端据此隐藏次日预测）。

    2026-10-14 用户要求：收盘前不得出现下一交易日预测。这里锁定标记的三条边界——
    盘中锚点=今天要标记；收盘后不标记；盘中但锚点是上一交易日（盘中降级）不标记
    （那种情况下目标日就是今天，属合法的盘前/盘后外推）。
    """
    monkeypatch.setattr(
        "src.core.trading_calendar.get_effective_trading_date",
        lambda market: date(2026, 10, 14),
    )
    monkeypatch.setattr(
        "src.core.trading_calendar.is_market_open",
        lambda market, day: True,
    )
    # 上海 2026-10-14 11:45 == UTC 03:45
    intraday = build_data_freshness(
        as_of_date="2026-10-14",
        market="cn",
        generated_at=datetime(2026, 10, 14, 3, 45, tzinfo=timezone.utc),
    )
    assert intraday["market_phase"] == "intraday"
    assert intraday["anchor_unfinished_today"] is True

    # 上海 2026-10-14 15:30 == UTC 07:30（已收盘）
    postclose = build_data_freshness(
        as_of_date="2026-10-14",
        market="cn",
        generated_at=datetime(2026, 10, 14, 7, 30, tzinfo=timezone.utc),
    )
    assert postclose["market_phase"] == "postclose"
    assert postclose["anchor_unfinished_today"] is False

    # 盘中降级：锚点回落到上一交易日 → 不拦截
    degraded = build_data_freshness(
        as_of_date="2026-10-13",
        market="cn",
        generated_at=datetime(2026, 10, 14, 3, 45, tzinfo=timezone.utc),
    )
    assert degraded["market_phase"] == "intraday"
    assert degraded["anchor_unfinished_today"] is False


def test_enrich_summary_adds_common_contract(monkeypatch) -> None:
    monkeypatch.setattr(
        "src.core.trading_calendar.get_effective_trading_date",
        lambda market: date(2026, 9, 28),
    )
    summary = {
        "last_close": 10.0,
        "pred_final_close": 10.5,
        "pred_change_pct": 5.0,
        "up_ratio": 100.0,
        "direction": "up",
        "confidence": 80.0,
        "dispersion_pct": 1.5,
    }
    enriched = enrich_summary(
        summary=summary,
        pred_df=_pred_df(7),
        last_close=10.0,
        samples_close=None,
        sample_count=5,
        quality={"consensus_score": 75, "data_quality_score": 100},
        as_of_date="2026-09-24",
        market="cn",
    )
    assert "confidence_components" in enriched
    assert "horizon_profile" in enriched
    assert set(enriched["horizon_forecasts"]) == {"1d", "3d", "5d", "7d"}
    assert enriched["data_freshness"]["is_stale"] is True
    assert enriched["bull_bear_ratio"] > 50
