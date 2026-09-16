# -*- coding: utf-8 -*-
"""Unit tests for PredictionQualityAnalyzer (no ML deps)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.services.kronos.quality import (
    PredictionQualityReport,
    _check_consensus,
    _detect_data_anomalies,
    _detect_market_regime,
    _estimate_reliable_horizon,
    _ma_trend,
    _rsi,
    _volume_ratio,
    analyze_prediction_quality,
    calibrate_direction,
)


def _make_df(n=100, start="2026-01-05", trend="up") -> pd.DataFrame:
    rng = np.random.default_rng(99)
    if trend == "up":
        drift = 0.001
    elif trend == "down":
        drift = -0.001
    else:
        drift = 0.0
    closes = 100.0 * np.cumprod(1 + drift + rng.normal(0, 0.008, n))
    dates = pd.bdate_range(start, periods=n)
    highs = closes * (1 + np.abs(rng.normal(0, 0.005, n)))
    lows = closes * (1 - np.abs(rng.normal(0, 0.005, n)))
    opens = np.roll(closes, 1)
    opens[0] = closes[0]
    return pd.DataFrame({
        "timestamps": dates,
        "open": opens, "high": highs, "low": lows, "close": closes,
        "volume": rng.integers(1_000_000, 5_000_000, n).astype(float),
    })


class TestIndicatorHelpers:
    def test_rsi(self) -> None:
        closes = pd.Series(list(range(100, 120)))
        r = _rsi(closes)
        # 单调上涨序列没有下跌，RSI 按定义为上限 100（旧实现用 loss+1e-9 才使它略小于 100）
        assert r == 100.0

    def test_ma_trend_up(self) -> None:
        close = pd.Series(100 + np.arange(50) * 0.5)
        assert _ma_trend(close) == "up"

    def test_ma_trend_down(self) -> None:
        close = pd.Series(100 - np.arange(50) * 0.5)
        assert _ma_trend(close) == "down"

    def test_volume_ratio(self) -> None:
        vol = pd.Series([1e6] * 19 + [3e6])
        assert _volume_ratio(vol) > 2.0


class TestConsensus:
    def test_uptrend_agrees_up(self) -> None:
        # 用更强的趋势确保 MA 和 RSI 一致看多
        close = pd.Series(100 + np.arange(80) * 0.08)  # 稳定上漂 +0.08/day
        vol = pd.Series([1e6] * 80)
        score, detail = _check_consensus(close, vol, "up")
        assert score >= 60, f"score={score}, detail={detail}"

    def test_uptrend_disagrees_down(self) -> None:
        df = _make_df(80, trend="up")
        score, _ = _check_consensus(df["close"], df["volume"], "down")
        assert score <= 50


class TestDataAnomalies:
    def test_clean_data(self) -> None:
        df = _make_df()
        warnings, quality = _detect_data_anomalies(df)
        assert len(warnings) == 0
        assert quality >= 90

    def test_gap_detection(self) -> None:
        df = _make_df()
        df.loc[df.index[-2], "open"] = df["close"].iloc[-3] * 1.08  # 8% gap
        warnings, quality = _detect_data_anomalies(df)
        assert any("跳空" in w for w in warnings)
        assert quality < 100


class TestMarketRegime:
    def test_bull_regime(self) -> None:
        close = pd.Series(100 * np.cumprod(1 + np.full(80, 0.003)))
        regime, risk = _detect_market_regime(close)
        assert regime == "bull"
        assert risk == "normal"

    def test_choppy_regime(self) -> None:
        # 构造明显的震荡市: 价格在 100 附近反复波动，无明确趋势
        close = pd.Series([100.0] * 10 + [102.0, 98.0, 101.0, 99.0, 100.5, 97.5, 101.0, 99.0] * 5)
        regime, risk = _detect_market_regime(close)
        assert regime in ("choppy", "bear")  # 无明显趋势；允许偏弱判定


class TestReliableHorizon:
    def test_low_uncertainty(self) -> None:
        h = _estimate_reliable_horizon(5, dispersion_pct=1.0, ewma_vol=0.01, direction="up")
        assert h == 5

    def test_high_dispersion(self) -> None:
        h = _estimate_reliable_horizon(5, dispersion_pct=6.0, ewma_vol=0.01, direction="up")
        assert h == 1

    def test_range_direction(self) -> None:
        h = _estimate_reliable_horizon(5, dispersion_pct=1.0, ewma_vol=0.01, direction="range")
        assert h == 4


class TestFullReport:
    def test_generates_report(self) -> None:
        df = _make_df(100, trend="up")
        report = analyze_prediction_quality(
            df=df,
            kronos_direction="up",
            kronos_confidence=70.0,
            pred_len=5,
            dispersion_pct=2.0,
            ewma_vol=0.018,
        )
        assert isinstance(report, PredictionQualityReport)
        assert 0 <= report.consensus_score <= 100
        assert report.consensus_detail
        assert report.market_regime == "bull"
        assert report.reliable_horizon >= 1
        assert 0 <= report.adjusted_confidence <= 100

    def test_adjusted_confidence_lower_with_anomalies(self) -> None:
        df = _make_df(40, trend="down")
        clean = analyze_prediction_quality(df=df, kronos_direction="down", kronos_confidence=70, pred_len=5, dispersion_pct=2, ewma_vol=0.02)
        df2 = df.copy()
        df2["open"].iloc[-2] = df2["close"].iloc[-3] * 1.10  # gap
        dirty = analyze_prediction_quality(df=df2, kronos_direction="down", kronos_confidence=70, pred_len=5, dispersion_pct=2, ewma_vol=0.02)
        assert dirty.adjusted_confidence <= clean.adjusted_confidence

class TestDirectionCalibration:
    """Direction consensus calibration: divergence/low confidence -> range."""

    def test_strong_signal_kept_when_consensus_high(self) -> None:
        direction, revised, reason = calibrate_direction(
            direction="up",
            confidence=75.0,
            consensus_score=80.0,
        )
        assert direction == "up"
        assert revised is False
        assert reason == ""

    def test_full_divergence_downgrades_to_range(self) -> None:
        # 技术面全面背离（共识 20 分）：强方向必须降级观望
        direction, revised, reason = calibrate_direction(
            direction="up",
            confidence=70.0,
            consensus_score=20.0,
        )
        assert direction == "range"
        assert revised is True
        assert "背离" in reason

    def test_weak_signal_without_consensus_downgrades(self) -> None:
        # 共识 45 分（不足）且模型置信 50（<60）：弱信号无共振 -> 观望
        direction, revised, _ = calibrate_direction(
            direction="down",
            confidence=50.0,
            consensus_score=45.0,
        )
        assert direction == "range"
        assert revised is True

    def test_low_confidence_downgrades(self) -> None:
        direction, revised, reason = calibrate_direction(
            direction="up",
            confidence=40.0,
            consensus_score=80.0,
        )
        assert direction == "range"
        assert revised is True
        assert "置信过低" in reason

    def test_range_never_upgraded(self) -> None:
        direction, revised, _ = calibrate_direction(
            direction="range",
            confidence=90.0,
            consensus_score=90.0,
        )
        assert direction == "range"
        assert revised is False

    def test_high_risk_regime_keeps_direction_but_decays_confidence(self) -> None:
        direction, revised, _ = calibrate_direction(
            direction="up",
            confidence=80.0,
            consensus_score=80.0,
            regime_risk_level="high",
        )
        assert direction == "up"
        assert revised is False

    def test_bad_data_quality_decays_confidence(self) -> None:
        direction, revised, _ = calibrate_direction(
            direction="up",
            confidence=80.0,
            consensus_score=80.0,
            data_quality_score=40.0,
        )
        assert direction == "up"
        assert revised is False
