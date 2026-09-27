# -*- coding: utf-8 -*-
"""Unit tests for Kronos forecast service helper functions (no ML deps)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from src.services.kronos.service import (
    _apply_price_limit,
    _build_next_day_forecast,
    _build_summary,
    _calibrate_prediction_path,
    _ewma_volatility,
    _infer_prediction_direction,
    _make_trading_timestamps,
    _prepare_history_df,
    resolve_price_limit_rate,
)


class TestResolvePriceLimitRate:
    def test_cn_mainboard(self) -> None:
        assert resolve_price_limit_rate("600519", "贵州茅台") == 0.10
        assert resolve_price_limit_rate("000001", "平安银行") == 0.10

    def test_cn_growth_and_star(self) -> None:
        assert resolve_price_limit_rate("300750", "宁德时代") == 0.20
        assert resolve_price_limit_rate("688981", "中芯国际") == 0.20

    def test_cn_st(self) -> None:
        assert resolve_price_limit_rate("600123", "ST山水") == 0.05
        assert resolve_price_limit_rate("000010", "*ST美丽") == 0.05

    def test_cn_bse(self) -> None:
        assert resolve_price_limit_rate("920748", "北交所股票") == 0.30

    def test_hk_us_no_limit(self) -> None:
        assert resolve_price_limit_rate("HK00700", "腾讯控股") is None
        assert resolve_price_limit_rate("AAPL", "苹果") is None


class TestEwmaVolatility:
    def test_basic(self) -> None:
        closes = pd.Series([100.0] * 5 + [101.0, 102.0, 103.0, 104.0, 105.0])
        vol = _ewma_volatility(closes)
        assert 0.0 < vol < 0.1

    def test_too_short_returns_default(self) -> None:
        vol = _ewma_volatility(pd.Series([100.0, 100.0]))
        assert vol == 0.02


def test_prepare_history_merges_warehouse_when_network_returns_too_few_rows(monkeypatch) -> None:
    warehouse = pd.DataFrame(
        {
            "date": pd.bdate_range(end="2026-09-17", periods=25),
            "open": np.arange(25, dtype=float) + 100.0,
            "high": np.arange(25, dtype=float) + 101.0,
            "low": np.arange(25, dtype=float) + 99.0,
            "close": np.arange(25, dtype=float) + 100.5,
            "volume": np.full(25, 1000.0),
            "amount": np.full(25, 100500.0),
        }
    )
    network = pd.DataFrame(
        {
            "date": [pd.Timestamp("2026-09-18")],
            "open": [130.0],
            "high": [132.0],
            "low": [129.0],
            "close": [131.0],
            "volume": [1200.0],
            "amount": [157200.0],
        }
    )

    class _Manager:
        def get_daily_data(self, stock_code: str, days: int, min_rows: int = 1):
            return network.copy(), "network"

    monkeypatch.setattr(
        "src.services.kronos.service._load_warehouse_history",
        lambda stock_code: warehouse.copy(),
    )

    df, source = _prepare_history_df("600577", lookback=20, manager=_Manager())

    assert source == "network+warehouse.duckdb"
    assert len(df) == 20
    assert pd.Timestamp(df.iloc[-1]["timestamps"]).strftime("%Y-%m-%d") == "2026-09-18"


def test_prepare_history_prefers_fresh_warehouse_without_network(monkeypatch) -> None:
    warehouse = pd.DataFrame(
        {
            "date": pd.bdate_range(end="2026-09-18", periods=30),
            "open": np.arange(30, dtype=float) + 100.0,
            "high": np.arange(30, dtype=float) + 101.0,
            "low": np.arange(30, dtype=float) + 99.0,
            "close": np.arange(30, dtype=float) + 100.5,
            "volume": np.full(30, 1000.0),
            "amount": np.full(30, 100500.0),
        }
    )

    class _Manager:
        def get_daily_data(self, *args, **kwargs):
            raise AssertionError("network should be skipped for fresh warehouse data")

    monkeypatch.setattr(
        "src.services.kronos.service._load_warehouse_history",
        lambda stock_code: warehouse.copy(),
    )
    monkeypatch.setattr(
        "src.core.trading_calendar.get_effective_trading_date",
        lambda market: date(2026, 9, 18),
    )

    df, source = _prepare_history_df("600577", lookback=20, manager=_Manager())

    assert source == "warehouse.duckdb"
    assert len(df) == 20
    assert pd.Timestamp(df.iloc[-1]["timestamps"]).strftime("%Y-%m-%d") == "2026-09-18"


class TestInferDirection:
    def test_up(self) -> None:
        direction, confidence = _infer_prediction_direction(3.5, 70.0)
        assert direction == "up"
        assert 0 <= confidence <= 100

    def test_down(self) -> None:
        direction, _ = _infer_prediction_direction(-2.0, 30.0)
        assert direction == "down"

    def test_range(self) -> None:
        direction, _ = _infer_prediction_direction(0.2, 52.0)
        assert direction == "range"


class TestApplyPriceLimit:
    def test_clips_to_10pct(self) -> None:
        idx = pd.date_range("2026-08-03", periods=2)
        pred = pd.DataFrame(
            {
                "open": [110.0, 120.0],
                "high": [115.0, 125.0],
                "low": [105.0, 115.0],
                "close": [112.0, 122.0],
            },
            index=idx,
        )
        out = _apply_price_limit(pred, last_close=100.0, limit_rate=0.10)
        assert out["close"].iloc[0] == pytest.approx(110.0)  # 100 * 1.10 上限
        assert out["close"].iloc[1] == pytest.approx(121.0)  # 110 * 1.10 上限

    def test_clips_to_20pct(self) -> None:
        idx = pd.date_range("2026-08-03", periods=1)
        pred = pd.DataFrame(
            {"open": [125.0], "high": [130.0], "low": [115.0], "close": [128.0]},
            index=idx,
        )
        out = _apply_price_limit(pred, last_close=100.0, limit_rate=0.20)
        assert out["close"].iloc[0] == pytest.approx(120.0)


class TestBuildSummary:
    def test_summary_fields(self) -> None:
        idx = pd.date_range("2026-08-03", periods=3)
        pred = pd.DataFrame(
            {
                "open": [101.0, 102.0, 103.0],
                "high": [103.0, 104.0, 105.0],
                "low": [100.0, 101.0, 102.0],
                "close": [102.0, 103.0, 104.0],
            },
            index=idx,
        )
        summary = _build_summary(last_close=100.0, pred_df=pred)
        assert summary["pred_final_close"] == 104.0
        assert summary["pred_change_pct"] == 4.0
        assert summary["up_days"] == 3
        assert summary["up_ratio"] == 100.0
        assert summary["direction"] == "up"
        assert 0 <= summary["confidence"] <= 100


class TestNextDayForecast:
    def _pred(self, close: float) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "open": [close - 0.1],
                "high": [close + 0.2],
                "low": [close - 0.3],
                "close": [close],
            },
            index=pd.DatetimeIndex(["2026-09-18"]),
        )

    def test_buy_requires_model_and_technical_consensus(self) -> None:
        samples = np.array([[101.0, 102.0], [102.0, 103.0], [103.0, 104.0]])
        result = _build_next_day_forecast(
            last_close=100.0,
            pred_df=self._pred(102.0),
            samples_close=samples,
            ewma_vol=0.01,
            dispersion_pct=0.8,
            consensus_score=70.0,
            data_quality_score=100.0,
            regime_risk_level="normal",
        )
        assert result["next_day_direction"] == "up"
        assert result["next_day_action"] == "buy"
        assert result["next_day_prob_up"] > 60
        assert result["next_day_confidence_components"]["evidence_score"] > 50

    def test_low_consensus_weak_direction_becomes_hold(self) -> None:
        samples = np.array([[98.0], [99.0], [97.0]])
        result = _build_next_day_forecast(
            last_close=100.0,
            pred_df=self._pred(98.0),
            samples_close=samples,
            ewma_vol=0.01,
            dispersion_pct=0.8,
            consensus_score=25.0,
            data_quality_score=90.0,
            regime_risk_level="elevated",
        )
        assert result["next_day_direction"] == "down"
        assert result["next_day_action"] == "hold"
        assert "技术共识" in result["next_day_action_reason"]

    def test_path_calibration_shrinks_low_consensus_overshoot(self) -> None:
        pred = pd.DataFrame(
            {
                "open": [97.0],
                "high": [97.5],
                "low": [96.5],
                "close": [97.0],
            },
            index=pd.DatetimeIndex(["2026-09-18"]),
        )
        calibrated, factor = _calibrate_prediction_path(
            pred_df=pred,
            last_close=100.0,
            ewma_vol=0.01,
            historical_closes=pd.Series([99.0, 100.0, 101.0, 100.0, 99.0, 100.0]),
            consensus_score=25.0,
        )
        assert factor == 0.55
        assert calibrated["close"].iloc[0] > pred["close"].iloc[0]
        assert calibrated["close"].iloc[0] < 100.0


class TestMakeTradingTimestamps:
    def test_skips_weekends(self) -> None:
        last = pd.Timestamp("2026-08-07")  # Friday
        ts = _make_trading_timestamps(last, 3)
        assert len(ts) == 3
        assert ts[0].weekday() == 0  # Monday
        assert ts[1].weekday() == 1  # Tuesday


class TestBuildConfidenceBands:
    def test_quantile_branch(self) -> None:
        from src.services.kronos.service import _build_confidence_bands

        upper, lower, upper95, lower95 = _build_confidence_bands(
            point_close=100.0,
            days_ahead=1,
            ewma_vol=0.02,
            samples_close=np.array([90.0, 95.0, 100.0, 108.0, 112.0]),
        )
        # 经验分位数围绕点预测，且 95% 边界比 86% 边界更宽
        assert upper >= 100.0 >= lower
        assert upper95 >= upper and lower95 <= lower

    def test_theoretical_branch(self) -> None:
        from src.services.kronos.service import _build_confidence_bands

        upper, lower, upper95, lower95 = _build_confidence_bands(
            point_close=100.0,
            days_ahead=2,
            ewma_vol=0.02,
            sample_std_pct=0.03,
        )
        assert upper > 100.0 > lower
        assert upper95 > upper and lower95 < lower

    def test_wide_band_larger_with_more_days(self) -> None:
        from src.services.kronos.service import _build_confidence_bands

        _, _, d1_upper, _ = _build_confidence_bands(100.0, 1, 0.02)
        _, _, d5_upper, _ = _build_confidence_bands(100.0, 5, 0.02)
        assert d5_upper > d1_upper


class TestDispersionCalibratedConfidence:
    def test_high_dispersion_lowers_confidence(self) -> None:
        from src.services.kronos.service import _infer_prediction_direction

        _, conf_low_disp = _infer_prediction_direction(3.5, 70.0, dispersion_pct=0.5)
        _, conf_high_disp = _infer_prediction_direction(3.5, 70.0, dispersion_pct=8.0)
        assert conf_high_disp < conf_low_disp
        assert 0 <= conf_high_disp <= 100

    def test_summary_passes_dispersion(self) -> None:
        from src.services.kronos.service import _build_summary

        idx = pd.date_range("2026-08-03", periods=3)
        pred = pd.DataFrame(
            {
                "open": [101.0, 102.0, 103.0],
                "high": [103.0, 104.0, 105.0],
                "low": [100.0, 101.0, 102.0],
                "close": [102.0, 103.0, 104.0],
            },
            index=idx,
        )
        summary = _build_summary(last_close=100.0, pred_df=pred, dispersion_pct=4.2)
        assert summary["dispersion_pct"] == 4.2
        # 无离散度时返回 None（兼容单次采样）
        assert _build_summary(100.0, pred)["dispersion_pct"] is None


class TestHolidayAwareTimestamps:
    def test_skips_cn_national_day_holiday(self) -> None:
        # 2026-09-30（周三）后，10-01/10-02 国庆休市，下一交易日为 10-08
        last = pd.Timestamp("2026-09-30")
        ts = _make_trading_timestamps(last, 3, market="cn")
        assert len(ts) == 3
        assert ts[0] == pd.Timestamp("2026-10-08")
        assert ts[1] == pd.Timestamp("2026-10-09")
        assert ts[2] == pd.Timestamp("2026-10-12")
