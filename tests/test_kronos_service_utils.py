# -*- coding: utf-8 -*-
"""Unit tests for Kronos forecast service helper functions (no ML deps)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from src.core.trading_calendar import MarketPhase
from src.services.kronos.service import (
    AMPLITUDE_RISK_RATIO,
    _align_pred_path_to_next_day,
    _anchor_bar_amount,
    _anchor_bar_volume,
    _apply_inference_profile_floor,
    _apply_price_limit,
    _build_next_day_forecast,
    _build_predicted_data,
    _build_summary,
    _calibrate_prediction_path,
    _ewma_volatility,
    _extract_first_bar_ohlc,
    _finite_price,
    _infer_prediction_direction,
    _make_trading_timestamps,
    _prepare_history_df,
    _recent_intraday_amplitude_pct,
    _reclip_future_bars_after_next_day_alignment,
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


def test_prepare_history_never_writes_zero_volume_on_realtime_anchor_bar(monkeypatch) -> None:
    """行情源缺量时，锚点 bar 必须前向携带历史量而不是写 0。

    0 会让 Kronos 把「今日量能崩塌」当成真实输入 token，而锚点 bar 正是决定下一根
    原始预测最强的那个 token，会系统性拉偏原始首根 bar。
    """
    network = pd.DataFrame(
        {
            "date": pd.bdate_range(end="2026-09-18", periods=25),
            "open": np.arange(25, dtype=float) + 100.0,
            "high": np.arange(25, dtype=float) + 101.0,
            "low": np.arange(25, dtype=float) + 99.0,
            "close": np.arange(25, dtype=float) + 100.5,
            "volume": np.full(25, 1000.0),
            "amount": np.full(25, 100500.0),
        }
    )

    class _Quote:
        price = 110.0
        open_price = 109.0
        high = 111.0
        low = 108.0
        volume = None
        amount = None

    class _Manager:
        def get_daily_data(self, stock_code: str, days: int, min_rows: int = 1):
            return network.copy(), "network"

        def get_realtime_quote(self, stock_code: str):
            return _Quote()

    monkeypatch.setattr(
        "src.services.kronos.service._load_warehouse_history",
        lambda stock_code: None,
    )
    monkeypatch.setattr(
        "src.core.trading_calendar.get_market_now",
        lambda market: pd.Timestamp("2026-09-22 10:00"),
    )
    monkeypatch.setattr("src.core.trading_calendar.is_market_open", lambda *args, **kwargs: True)
    # 「此刻是否在盘中」现在由 infer_market_phase（时段感知）判定，不再看 is_market_open；
    # 只挡前者是旧写法，会让这条用例永远拿不到实时锚点 bar。
    monkeypatch.setattr(
        "src.core.trading_calendar.infer_market_phase",
        lambda *args, **kwargs: MarketPhase.INTRADAY,
    )

    df, source = _prepare_history_df(
        "600577", lookback=20, manager=_Manager(), require_intraday=True
    )

    assert source == "network+realtime"
    anchor = df.iloc[-1]
    assert pd.Timestamp(anchor["timestamps"]).strftime("%Y-%m-%d") == "2026-09-22"
    assert anchor["volume"] == pytest.approx(1000.0)
    assert anchor["amount"] == pytest.approx(110000.0)


def test_anchor_bar_volume_prefers_quote_then_history_then_none() -> None:
    history = pd.DataFrame({"volume": [900.0, 1200.0, 1100.0]})

    class _WithVolume:
        volume = 3456.0

    class _ZeroVolume:
        volume = 0

    class _NoVolume:
        pass

    assert _anchor_bar_volume(history, _WithVolume()) == pytest.approx(3456.0)
    assert _anchor_bar_volume(history, _ZeroVolume()) == pytest.approx(1100.0)
    assert _anchor_bar_volume(history, _NoVolume()) == pytest.approx(1100.0)
    assert _anchor_bar_volume(pd.DataFrame({"volume": [0.0, 0.0]}), _NoVolume()) is None


def test_anchor_bar_amount_falls_back_to_price_times_volume() -> None:
    class _NoAmount:
        amount = None

    assert _anchor_bar_amount(_NoAmount(), 10.0, 250.0) == pytest.approx(2500.0)

    class _WithAmount:
        amount = 777.0

    assert _anchor_bar_amount(_WithAmount(), 10.0, 250.0) == pytest.approx(777.0)
    assert np.isnan(_anchor_bar_amount(_NoAmount(), 10.0, None))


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
        assert out["open"].iloc[0] == pytest.approx(110.0)
        assert out["high"].iloc[0] == pytest.approx(110.0)
        assert out["low"].iloc[0] == pytest.approx(105.0)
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

    def test_resolves_limit_per_predicted_trading_day(self, monkeypatch) -> None:
        from src.services import ohlc_forecast

        monkeypatch.setattr(
            ohlc_forecast,
            "price_limit_pct_for",
            lambda code, name=None, as_of=None: None if pd.Timestamp(as_of).day == 3 else 20.0,
        )
        pred = pd.DataFrame(
            {
                "open": [145.0, 250.0],
                "high": [160.0, 260.0],
                "low": [140.0, 200.0],
                "close": [150.0, 250.0],
            },
            index=pd.date_range("2026-08-03", periods=2),
        )

        out = _apply_price_limit(
            pred,
            last_close=100.0,
            limit_rate=None,
            stock_code="301686",
        )

        assert out["close"].iloc[0] == pytest.approx(150.0)  # IPO 豁免日不套常规限幅
        assert out["close"].iloc[1] == pytest.approx(180.0)  # 下一预测交易日按 ±20% 恢复
        assert out["high"].iloc[1] == pytest.approx(180.0)
        assert out.index.equals(pred.index)
        assert out.columns.equals(pred.columns)


def test_reclip_after_alignment_preserves_first_bar_and_limits_future_bars(monkeypatch) -> None:
    from src.services import ohlc_forecast

    monkeypatch.setattr(
        ohlc_forecast,
        "price_limit_pct_for",
        lambda code, name=None, as_of=None: None if pd.Timestamp(as_of).day == 3 else 20.0,
    )
    pred = pd.DataFrame(
        {
            "open": [129.0, 260.0, 320.0],
            "high": [130.0, 280.0, 340.0],
            "low": [128.0, 250.0, 300.0],
            "close": [130.0, 270.0, 330.0],
        },
        index=pd.date_range("2026-08-03", periods=3),
    )

    output = _reclip_future_bars_after_next_day_alignment(
        pred,
        ewma_vol=0.10,
        limit_rate=None,
        stock_code="301686",
        stock_name="测试股票",
    )

    assert output is not None
    assert output.iloc[0].equals(pred.iloc[0])
    previous_close = float(output["close"].iloc[0])
    for _, row in output.iloc[1:].iterrows():
        upper = previous_close * 1.20
        lower = previous_close * 0.80
        for column in ("open", "high", "low", "close"):
            assert lower - 1e-9 <= float(row[column]) <= upper + 1e-9
        assert float(row["high"]) >= max(float(row["open"]), float(row["close"]))
        assert float(row["low"]) <= min(float(row["open"]), float(row["close"]))
        previous_close = float(row["close"])


def test_kronos_confidence_bands_follow_mixed_daily_limit_rules(monkeypatch) -> None:
    """置信区间按逐个目标日复合规则，不把首日 IPO 豁免套给整段路径。"""
    import src.services.kronos.service as service
    from src.services import ohlc_forecast

    monkeypatch.setattr(
        ohlc_forecast,
        "price_limit_pct_for",
        lambda code, name=None, as_of=None: None if pd.Timestamp(as_of).day == 3 else 20.0,
    )
    monkeypatch.setattr(
        service,
        "_build_confidence_bands",
        lambda **kwargs: (1000.0, 0.01, 2000.0, 0.005),
    )
    pred = pd.DataFrame(
        {
            "open": [129.0, 155.0],
            "high": [130.0, 156.0],
            "low": [128.0, 154.0],
            "close": [130.0, 156.0],
        },
        index=pd.date_range("2026-08-03", periods=2),
    )

    output = _build_predicted_data(
        pred_df=pred,
        samples_close=None,
        last_close=100.0,
        ewma_volatility=0.10,
        first_bar_dispersion_pct=None,
        sample_std_pct_series=None,
        band_multiplier=1.0,
        limit_rate=None,
        stock_code="301686",
        up_ratio=50.0,
        reliable_horizon=2,
        stock_name="测试股票",
        apply_price_limit=True,
    )

    expected_bounds = [(70.0, 130.0), (56.0, 156.0)]
    for bar, (lower, upper) in zip(output, expected_bounds, strict=True):
        assert bar["lower_bound_95"] == pytest.approx(lower)
        assert bar["upper_bound_95"] == pytest.approx(upper)
        assert bar["lower_bound_95"] <= bar["close"] <= bar["upper_bound_95"]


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

    @pytest.fixture(autouse=True)
    def _pin_raw_model_output(self, monkeypatch) -> None:
        """本类用例校验的是**收缩/锚定之前**的底层逻辑（方向 / 共识 / 振幅诊断）。

        「幅度收缩」（``NEXT_DAY_SHRINK``，默认 0.1）会把预测幅度压到约 1/10，
        「开盘锚定」（``NEXT_DAY_OPEN_ANCHOR``，默认 0）会把次日开盘直接钉在昨收，
        「高·低收缩」（``NEXT_DAY_HILO_SHRINK``，默认 1.0）决定极值是否也被压 ——
        于是同一条预测会被判成 ``range``、高价更贴近锚点。那是对外口径议题，分别由
        ``test_shrink_compresses_amplitude_keeps_direction_and_amplitude_diagnostic``
        与 ``test_open_anchor_pins_open_to_prev_close`` 覆盖。
        这里把三个系数都固定回 1.0，保证既有断言仍在测它们本来要测的东西。
        """
        import src.services.kronos.service as svc

        # 2026-10-11：次日四价新增 clamp 模式（默认，按 EWMA 波动隐含区间收敛）；
        # 本类用例校验的是「收敛之前」的底层逻辑，故显式切回 affine 模式 + k=1.0 原样透传。
        monkeypatch.setenv("KRONOS_NEXT_DAY_MODE", "affine")
        monkeypatch.setattr(svc, "NEXT_DAY_SHRINK", 1.0)
        monkeypatch.setattr(svc, "NEXT_DAY_OPEN_ANCHOR", 1.0)
        monkeypatch.setattr(svc, "NEXT_DAY_HILO_SHRINK", 1.0)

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

    def test_next_day_interval_respects_price_limit_boundary(self) -> None:
        samples = np.array([[20.0], [24.0], [28.32], [45.0], [80.0]])
        result = _build_next_day_forecast(
            last_close=27.0,
            pred_df=self._pred(28.32),
            samples_close=samples,
            ewma_vol=0.18,
            dispersion_pct=12.0,
            consensus_score=45.0,
            data_quality_score=80.0,
            regime_risk_level="normal",
            limit_rate=0.10,
        )

        assert result["next_day_range_low"] >= 24.30
        assert result["next_day_range_high"] <= 29.70
        assert result["next_day_range_low"] <= result["next_day_close"]
        assert result["next_day_range_high"] >= result["next_day_close"]

    def test_interval_risk_high_when_recent_swing_far_exceeds_predicted_range(self) -> None:
        """近 20 日实际振幅远大于模型预测振幅 → high；且提示不得改动任何预测价。"""
        result = _build_next_day_forecast(
            last_close=100.0,
            pred_df=self._pred(102.0),
            samples_close=None,
            ewma_vol=0.01,
            dispersion_pct=0.8,
            consensus_score=70.0,
            data_quality_score=100.0,
            regime_risk_level="normal",
            recent_amplitude_pct=5.0,
        )
        # 预测振幅 = (102.2 - 101.7) / 101.9 ≈ 0.49%
        assert result["next_day_pred_amplitude_pct"] == pytest.approx(0.49, abs=0.01)
        assert result["next_day_recent_amplitude_pct"] == 5.0
        assert result["next_day_amplitude_ratio"] > AMPLITUDE_RISK_RATIO
        assert result["next_day_range_risk"] == "high"
        # 只做提示：预测价不受影响
        assert result["next_day_high"] == 102.2
        assert result["next_day_low"] == 101.7

    def test_interval_risk_normal_when_predicted_range_covers_recent_swing(self) -> None:
        """预测区间已覆盖该股近期实际波动 → normal，UI 不得出提示（防误报）。

        与上一例同输入、只把 recent_amplitude_pct 换成 0.3%：预测振幅 ≈0.49% 已经
        大于该股近期波动，属"模型区间够宽"，阈值两侧各测一次。
        """
        result = _build_next_day_forecast(
            last_close=100.0,
            pred_df=self._pred(102.0),
            samples_close=None,
            ewma_vol=0.01,
            dispersion_pct=0.8,
            consensus_score=70.0,
            data_quality_score=100.0,
            regime_risk_level="normal",
            recent_amplitude_pct=0.3,
        )
        assert result["next_day_amplitude_ratio"] < AMPLITUDE_RISK_RATIO
        assert result["next_day_range_risk"] == "normal"

    def test_interval_risk_absent_without_recent_amplitude(self) -> None:
        """未传近 20 日振幅（确定性兜底引擎旧调用方）时风险字段为 None，不影响其余输出。"""
        result = _build_next_day_forecast(
            last_close=100.0,
            pred_df=self._pred(102.0),
            samples_close=None,
            ewma_vol=0.01,
            dispersion_pct=0.8,
            consensus_score=70.0,
            data_quality_score=100.0,
            regime_risk_level="normal",
        )
        # 三个风险字段整体缺席：前端据此判定"无数据"，不会渲染成 ratio=0 的假 neutral
        assert result["next_day_recent_amplitude_pct"] is None
        assert result["next_day_amplitude_ratio"] is None
        assert result["next_day_range_risk"] is None
        # 预测振幅本身仍照常给出（它只依赖预测帧，与历史振幅无关）
        assert result["next_day_pred_amplitude_pct"] == pytest.approx(0.49, abs=0.01)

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


    def test_shrink_compresses_amplitude_keeps_direction_and_amplitude_diagnostic(self, monkeypatch) -> None:
        """收盘幅度收缩：k=0.1 时收盘按 1/10 压缩、方向 sign 不变，振幅诊断不受影响。

        依据：640 个真实滚动窗口实测，模型对次日「幅度」无信息量——
        k=1.0 MAPE 2.630% / k=0.1 MAPE 2.208%（最优）；故只收缩收盘，保留方向与区间。
        **高/低不参与收缩**（``NEXT_DAY_HILO_SHRINK`` 默认 1.0 保持模型原始输出）：
        它们是极值而非水平，收缩会系统性压扁日内波动，见该常量注释。
        """
        import src.services.kronos.service as svc

        monkeypatch.setenv("KRONOS_NEXT_DAY_MODE", "affine")
        args = dict(
            last_close=100.0,
            # 收盘取 100.2：模型原始区间 [99.9, 100.4] 恰好包含锚点 100.0，
            # 这样包络不会额外拉伸，才测得到「高/低 == 原始」本身。
            pred_df=self._pred(100.2),
            samples_close=np.array([[100.2]]),
            ewma_vol=0.01,
            dispersion_pct=0.8,
            consensus_score=70.0,
            data_quality_score=100.0,
            regime_risk_level="normal",
        )
        monkeypatch.setattr(svc, "NEXT_DAY_SHRINK", 1.0)
        raw = _build_next_day_forecast(**args)
        monkeypatch.setattr(svc, "NEXT_DAY_SHRINK", 0.1)
        shrunk = _build_next_day_forecast(**args)

        # 收盘 = 锚点 + 0.1 × (原始 − 锚点)
        assert shrunk["next_day_close"] == pytest.approx(
            100.0 + 0.1 * (raw["next_day_close"] - 100.0), abs=0.02
        )
        # 高/低保持模型原始输出（本用例系数为 1.0，且锚点在原始区间内）
        assert shrunk["next_day_high"] == pytest.approx(raw["next_day_high"], abs=0.02)
        assert shrunk["next_day_low"] == pytest.approx(raw["next_day_low"], abs=0.02)
        # 方向未反转（涨跌幅按比例压缩）
        assert raw["next_day_change_pct"] > 0
        assert shrunk["next_day_change_pct"] == pytest.approx(raw["next_day_change_pct"] * 0.1, abs=0.05)
        # 振幅诊断仍取自模型原始预测，不随收缩变化
        assert shrunk["next_day_pred_amplitude_pct"] == pytest.approx(
            raw["next_day_pred_amplitude_pct"], abs=0.02
        )


    def test_open_anchor_pins_open_to_prev_close(self, monkeypatch) -> None:
        """开盘锚定：k=0 时次日开盘恒等于前收，且 low<=open<=high 包络仍成立。

        依据：640 个真实窗口实测，开盘缺口方向命中率仅 43.4%（不如瞎猜）、
        模型开盘 MAE 1.491%，而直接锚定昨收只有 0.803%（≈该样本平均绝对跳空
        0.802%，已达理论最优），故模型对次日开盘零信息量。
        """
        import src.services.kronos.service as svc

        monkeypatch.setenv("KRONOS_NEXT_DAY_MODE", "affine")
        monkeypatch.setattr(svc, "NEXT_DAY_OPEN_ANCHOR", 0.0)
        out = _build_next_day_forecast(
            last_close=100.0,
            pred_df=self._pred(102.0),
            samples_close=np.array([[102.0]]),
            ewma_vol=0.01,
            dispersion_pct=0.8,
            consensus_score=70.0,
            data_quality_score=100.0,
            regime_risk_level="normal",
        )
        assert out["next_day_open"] == pytest.approx(100.0, abs=0.01)
        # 本用例锚点 100 落在模型原始区间 [101.7, 102.2] **之外**，这是「开盘锚定昨收」
        # 与「高·低保持原始」唯一会冲突的场景：日线物理上必须 low<=open<=high，
        # 此时以包络一致性优先 —— 把 low 拉到锚点，高点不动。
        # （实测生产数据中锚点通常落在模型区间内，不会触发该拉伸。）
        assert out["next_day_low"] == pytest.approx(100.0, abs=0.02)
        assert out["next_day_high"] == pytest.approx(102.2, abs=0.02)
        assert out["next_day_low"] <= out["next_day_open"] <= out["next_day_high"]


class TestRawFirstBarExtraction:
    def _frame(self, **overrides) -> pd.DataFrame:
        values = {
            "open": [101.0],
            "high": [101.8],
            "low": [100.7],
            "close": [101.4],
        }
        values.update(overrides)
        return pd.DataFrame(values, index=pd.DatetimeIndex(["2026-09-18"]))

    def test_preserves_raw_values_and_flags_physical_violation(self) -> None:
        raw = _extract_first_bar_ohlc(
            self._frame(high=[100.9]),
            last_close=101.0,
        )

        assert raw["open"] == 101.0
        assert raw["high"] == 100.9
        assert raw["low"] == 100.7
        assert raw["close"] == 101.4
        assert raw["physical_invalid"] is True

    def test_nan_values_fall_back_to_last_close_without_crashing(self) -> None:
        raw = _extract_first_bar_ohlc(
            self._frame(open=[np.nan], high=[np.nan], low=[np.nan], close=[np.nan]),
            last_close=88.0,
        )

        assert _finite_price(raw["open"], 0.0) == 88.0
        assert _finite_price(raw["high"], 0.0) == 88.0
        assert _finite_price(raw["low"], 0.0) == 88.0
        assert _finite_price(raw["close"], 0.0) == 88.0
        assert raw["physical_invalid"] is False


def test_inference_profile_floor_upgrades_default_horizon_params() -> None:
    effective, requested, adjustments = _apply_inference_profile_floor(
        lookback=120,
        pred_len=3,
        temperature=0.3,
        top_p=0.9,
        sample_count=3,
    )

    assert requested["lookback"] == 120
    assert effective["lookback"] == 180
    assert effective["sample_count"] == 5
    assert set(adjustments) == {"lookback", "sample_count"}


def test_inference_profile_floor_preserves_debug_overrides() -> None:
    effective, requested, adjustments = _apply_inference_profile_floor(
        lookback=20,
        pred_len=3,
        temperature=0.3,
        top_p=0.9,
        sample_count=1,
    )

    assert effective == requested
    assert adjustments == {}


def test_first_bar_dispersion_controls_next_day_confidence(monkeypatch) -> None:
    import src.services.kronos.service as svc

    monkeypatch.setattr(svc, "NEXT_DAY_SHRINK", 1.0)
    monkeypatch.setattr(svc, "NEXT_DAY_OPEN_ANCHOR", 1.0)
    monkeypatch.setattr(svc, "NEXT_DAY_HILO_SHRINK", 1.0)
    pred = pd.DataFrame(
        {
            "open": [100.1],
            "high": [100.4],
            "low": [99.8],
            "close": [100.2],
        },
        index=pd.DatetimeIndex(["2026-09-18"]),
    )
    common = dict(
        last_close=100.0,
        pred_df=pred,
        samples_close=np.array([[100.2], [100.1], [100.3]]),
        ewma_vol=0.01,
        consensus_score=70.0,
        data_quality_score=100.0,
        regime_risk_level="normal",
    )

    narrow = _build_next_day_forecast(
        **common,
        dispersion_pct=1.0,
        first_bar_dispersion_pct=0.2,
    )
    wide = _build_next_day_forecast(
        **common,
        dispersion_pct=1.0,
        first_bar_dispersion_pct=8.0,
    )

    assert wide["next_day_confidence"] < narrow["next_day_confidence"]


class TestAlignPredPathToNextDay:
    """K 线图 ↔ 「下一交易日」卡片的口径对齐契约。

    ``predicted_data``（图）取自 ``pred_df``，而卡片取自 ``next_day_*``；不对齐时同一屏
    会出现两个「开盘 / 收盘」——实测 600641 2026-10-09：图 44.75 / 43.66，卡 45.00 / 44.87。
    对齐规则：首根 = 卡片四个价；其余整体平移 ``delta = 卡片收盘 − 原始首根收盘``，
    使「第二根开盘 == 首根收盘」继续成立（无跳空），并保留每根 K 线的形状。
    """

    def _pred(self) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "open": [44.75, 43.66, 43.00],
                "high": [45.38, 44.78, 44.00],
                "low": [42.68, 41.63, 41.00],
                "close": [43.66, 42.49, 42.00],
            },
            index=pd.DatetimeIndex(["2026-10-12", "2026-10-13", "2026-10-14"]),
        )

    def _card(self) -> dict:
        return {
            "next_day_open": 45.00,
            "next_day_high": 45.38,
            "next_day_low": 42.68,
            "next_day_close": 44.87,
        }

    def test_first_bar_matches_card_field_by_field(self) -> None:
        aligned = _align_pred_path_to_next_day(self._pred(), self._card())

        row0 = aligned.iloc[0]
        assert (
            float(row0["open"]),
            float(row0["high"]),
            float(row0["low"]),
            float(row0["close"]),
        ) == (45.00, 45.38, 42.68, 44.87)
        assert list(aligned.index) == list(self._pred().index)

    def test_tail_shifted_by_delta_keeps_path_continuous(self) -> None:
        source = self._pred()
        card = self._card()
        delta = card["next_day_close"] - float(source.iloc[0]["close"])

        aligned = _align_pred_path_to_next_day(source, card)

        # 平移量恰为首根收盘的位移：保留实体/影线形状（OHLC 同位移）
        for idx in range(1, len(source)):
            for column in ("open", "high", "low", "close"):
                assert float(aligned.iloc[idx][column]) == pytest.approx(
                    float(source.iloc[idx][column]) + delta
                )
        # 恒定位移保留原路径的衔接关系：输入连续（此处刻意构造 bar1.open == bar0.close）
        # 则输出仍连续 ⇒ 对齐本身不会新增跳空
        assert float(source.iloc[1]["open"]) == float(source.iloc[0]["close"])
        assert float(aligned.iloc[1]["open"]) == pytest.approx(float(aligned.iloc[0]["close"]))

    def test_existing_gap_is_preserved_not_amplified(self) -> None:
        source = self._pred()
        # 真实路径可能自带缺口（_calibrate_prediction_path 逐根各自缩放会引入不连续）
        source.loc[source.index[1], "open"] = 43.00
        source.loc[source.index[0], "close"] = 43.66
        delta = self._card()["next_day_close"] - 43.66

        aligned = _align_pred_path_to_next_day(source, self._card())

        # 缺口大小原样保留，既不被放大也不被抹平
        source_gap = float(source.iloc[1]["open"]) - float(source.iloc[0]["close"])
        aligned_gap = float(aligned.iloc[1]["open"]) - float(aligned.iloc[0]["close"])
        assert aligned_gap == pytest.approx(source_gap)
        assert float(aligned.iloc[1]["open"]) == pytest.approx(43.00 + delta)

    def test_gap_between_later_bars_is_preserved(self) -> None:
        source = self._pred()
        aligned = _align_pred_path_to_next_day(source, self._card())

        # 恒定位移保持的是「绝对差」：第三根相对第二根的价差不变，路径形态不被改写
        source_gap = float(source.iloc[2]["close"]) - float(source.iloc[1]["close"])
        aligned_gap = float(aligned.iloc[2]["close"]) - float(aligned.iloc[1]["close"])
        assert aligned_gap == pytest.approx(source_gap)

    def test_does_not_mutate_input(self) -> None:
        source = self._pred()
        _align_pred_path_to_next_day(source, self._card())

        # pred_df 会被 summary / predicted_data 共用，就地改写会串到别处
        assert float(source.iloc[0]["open"]) == 44.75
        assert float(source.iloc[0]["close"]) == 43.66
        assert float(source.iloc[1]["open"]) == 43.66

    @pytest.mark.parametrize("missing", ["next_day_open", "next_day_close"])
    def test_card_field_missing_keeps_raw_path(self, missing: str) -> None:
        card = self._card()
        card[missing] = None

        aligned = _align_pred_path_to_next_day(self._pred(), card)

        # 卡片字段不全时整条路径都不动：宁可不改，也不能写出半张卡片口径的 K 线
        assert float(aligned.iloc[0]["open"]) == 44.75
        assert float(aligned.iloc[1]["open"]) == 43.66
        assert float(aligned.iloc[2]["close"]) == 42.00

    def test_zero_or_negative_card_value_keeps_raw_path(self) -> None:
        card = self._card()
        card["next_day_low"] = 0.0

        aligned = _align_pred_path_to_next_day(self._pred(), card)

        assert float(aligned.iloc[0]["low"]) == 42.68
        assert float(aligned.iloc[1]["low"]) == 41.63

    def test_missing_price_column_keeps_input(self) -> None:
        broken = self._pred().drop(columns=["low"])

        aligned = _align_pred_path_to_next_day(broken, self._card())

        assert "low" not in aligned.columns
        assert float(aligned.iloc[0]["open"]) == 44.75

    def test_empty_pred_df_and_missing_card_return_input(self) -> None:
        empty = pd.DataFrame(columns=["open", "high", "low", "close"])
        assert _align_pred_path_to_next_day(empty, self._card()).empty
        assert _align_pred_path_to_next_day(None, self._card()) is None

        # 无卡片（_build_next_day_forecast 返回 {}）时原样返回
        assert float(_align_pred_path_to_next_day(self._pred(), {}).iloc[0]["open"]) == 44.75
        assert float(_align_pred_path_to_next_day(self._pred(), None).iloc[0]["open"]) == 44.75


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


class TestRecentIntradayAmplitude:
    """近 20 日实际盘中振幅中位数：口径与预测侧一致（(high-low)/open），且只用已发生的 K 线。

    为什么取中位数而不是均值：这段口径要和模型的预测振幅比大小，用均值时一根涨跌停
    大阳线就能把"该股典型波动"抬高一倍，导致提示误触发；中位数抗单日异常。
    为什么分母取开盘价而不是昨收：与预测侧同一算法（预测振幅也用 (高-低)/开），
    口径不同会让比值失去可比性。
    """

    @staticmethod
    def _df(amps: list) -> pd.DataFrame:
        """构造 open 恒为 100 的日线，使 (high-low)/open 恰好等于传入的振幅（%）。"""
        return pd.DataFrame(
            {
                "open": [100.0] * len(amps),
                "high": [100.0 + a / 2 for a in amps],
                "low": [100.0 - a / 2 for a in amps],
            }
        )

    def test_median_over_window(self) -> None:
        # 刻意用偏态样本：中位 1、均值 4.8 —— 只有断言 1 才能证明取的是中位数；
        # 用对称样本（如 2/4/6/8/10）中位与均值都是 6，测不出中位数与均值的差别。
        assert _recent_intraday_amplitude_pct(self._df([1.0, 1.0, 1.0, 1.0, 20.0]), window=5) == pytest.approx(1.0)

    def test_only_last_rows_are_used(self) -> None:
        # 前 5 天 20% 振幅不应影响「近 3 日」口径（避免未来/陈旧数据污染）
        assert _recent_intraday_amplitude_pct(self._df([20.0] * 5 + [1.0, 2.0, 3.0]), window=3) == pytest.approx(2.0)

    def test_missing_columns_returns_none(self) -> None:
        # 只有收盘价的历史帧（部分数据源）必须降级为 None，而不是抛异常打断预测主链路
        assert _recent_intraday_amplitude_pct(pd.DataFrame({"close": [1.0, 2.0]})) is None

    def test_empty_frame_returns_none(self) -> None:
        assert _recent_intraday_amplitude_pct(self._df([])) is None

    def test_zero_open_is_ignored(self) -> None:
        # open=0 属脏数据：只丢该行（分母为 0 会得到 inf/NaN），不整段作废、也不把 0 当振幅
        df = self._df([4.0, 8.0])
        df.loc[1, "open"] = 0.0
        assert _recent_intraday_amplitude_pct(df, window=2) == pytest.approx(4.0)
