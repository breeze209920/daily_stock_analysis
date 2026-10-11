# -*- coding: utf-8 -*-

from __future__ import annotations

import numpy as np
import pandas as pd

from src.services.kronos.horizon_validation import backtest_horizon_history


def _history(bars: int = 180) -> pd.DataFrame:
    close = 100.0 * np.cumprod(1.0 + np.sin(np.arange(bars) / 11.0) * 0.002 + 0.0008)
    return pd.DataFrame(
        {
            "timestamps": pd.bdate_range("2025-01-01", periods=bars),
            "open": close * 0.998,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": np.linspace(1_000_000, 2_000_000, bars),
        }
    )


def test_horizon_backtest_returns_standard_cycle_metrics() -> None:
    result = backtest_horizon_history(
        _history(),
        horizons=(3, 5, 7),
        min_history=60,
        stride=5,
        max_windows=20,
        stock_code="600519",
        stock_name="贵州茅台",
    )
    assert result["success"] is True
    assert result["windows"] > 0
    assert set(result["horizons"]) == {"3d", "5d", "7d"}
    assert result["contexts"]["3d"]
    for metrics in result["horizons"].values():
        assert metrics["samples"] > 0
        assert metrics["mape_pct"] is not None
        assert metrics["coverage_86"] is not None


def test_horizon_backtest_fails_open_on_short_history() -> None:
    result = backtest_horizon_history(_history(30))
    assert result["success"] is False
    assert result["horizons"] == {}


# ─────────────────────────────────────────────────────────────────────────────
# 方向口径（2026-10-07 修复）：预测侧不套中性带、实际侧中性带内不可判
# ─────────────────────────────────────────────────────────────────────────────

def test_direction_hit_uses_pure_sign_without_predicted_band() -> None:
    """实际位移须超中性带才可判；预测侧不施加中性带，只看涨跌符号。"""
    from src.services.kronos.horizon_validation import _direction_hit

    # 实际位移落在中性带内 → 不可判方向，必须返回 None（不可计为错误）
    assert _direction_hit(1.5, 0.3, 0.5) is None
    assert _direction_hit(-1.5, -0.3, 0.5) is None

    # 预测被收缩到接近 0 但符号正确 → 记对
    # （旧三分类口径会因预测落在 ±0.5% 内被标 range 而误判为错）
    assert _direction_hit(0.01, 2.0, 0.5) is True
    assert _direction_hit(-0.01, -2.0, 0.5) is True

    # 符号相反 → 记错
    assert _direction_hit(1.2, -2.0, 0.5) is False


def test_direction_accuracy_excludes_unjudgeable_samples_from_denominator() -> None:
    """direction_samples 只计可判方向样本，不可判样本不得进入方向准确率分母。"""
    from src.services.kronos.horizon_validation import _aggregate_rows

    rows = [
        {
            "direction_hit": True,
            "absolute_error": 1.0,
            "absolute_pct_error": 1.0,
            "bias_pct": 0.0,
            "covered_86": True,
        },
        {
            "direction_hit": None,
            "absolute_error": 0.2,
            "absolute_pct_error": 0.2,
            "bias_pct": 0.0,
            "covered_86": True,
        },
    ]
    agg = _aggregate_rows(rows)
    assert agg["samples"] == 2
    assert agg["direction_samples"] == 1
    assert agg["direction_accuracy"] == 100.0


def test_confidence_factor_disabled_by_default_and_formula_when_enabled(monkeypatch) -> None:
    """置信度打折默认关闭（方向指标在时间上不可辨识）；打开开关后公式照旧生效。"""
    from src.services.kronos import horizon_calibration as hc

    rich = {
        "samples": 600,
        "direction_samples": hc.MIN_DIRECTION_SAMPLES_FOR_FACTOR,
        "direction_accuracy": 51.9,
        "coverage_86": 66.0,
        "bias_pct": -0.5,
    }

    # 默认：不打折也不加成，方向指标仅作为诊断字段保留
    assert hc.ENABLE_EMPIRICAL_CONFIDENCE_DISCOUNT is False
    default_out = hc.derive_correction(rich)
    assert default_out["confidence_factor"] == 1.0
    assert default_out["direction_accuracy"] == 51.9

    # 打开开关：按 accuracy / 55 打折，并遵守 [0.55, 1.10] 区间
    monkeypatch.setattr(hc, "ENABLE_EMPIRICAL_CONFIDENCE_DISCOUNT", True)
    assert hc.derive_correction(rich)["confidence_factor"] == round(51.9 / 55.0, 4)


def test_confidence_factor_stays_neutral_below_min_direction_samples(monkeypatch) -> None:
    """即便打开打折开关，可判方向样本不足时也必须保持 1.0（无证据不打折）。"""
    from src.services.kronos import horizon_calibration as hc

    monkeypatch.setattr(hc, "ENABLE_EMPIRICAL_CONFIDENCE_DISCOUNT", True)
    thin = hc.derive_correction(
        {
            "samples": 30,
            "direction_samples": hc.MIN_DIRECTION_SAMPLES_FOR_FACTOR - 1,
            "direction_accuracy": 0.0,
            "coverage_86": 66.0,
            "bias_pct": -0.5,
        }
    )
    assert thin["confidence_factor"] == 1.0


# ─────────────────────────────────────────────────────────────────────────────
# 预测器注入：标定可切换到线上真正使用的 Kronos 模型（代理模型不匹配修复）
# ─────────────────────────────────────────────────────────────────────────────

def test_backtest_horizon_history_uses_injected_predictor() -> None:
    """predictor 可注入，且聚合/载荷逻辑与默认预测器完全一致。"""
    from src.services.kronos.horizon_validation import backtest_horizon_history

    seen: list[tuple[int, int, str]] = []

    def fake_predictor(history, pred_len, stock_code, stock_name=None):
        seen.append((len(history), pred_len, stock_code))
        anchor = float(history["close"].iloc[-1])
        close = pd.Series([anchor * (1.01 ** (i + 1)) for i in range(pred_len)])
        return {
            "base": pd.DataFrame({"close": close}),
            "optimistic": pd.DataFrame({"close": close * 1.05}),
            "pessimistic": pd.DataFrame({"close": close * 0.95}),
        }

    result = backtest_horizon_history(
        _history(),
        horizons=(1, 3),
        min_history=60,
        stride=5,
        max_windows=4,
        stock_code="TEST",
        predictor=fake_predictor,
    )
    assert result["success"] is True
    assert result["windows"] == 4
    # 预测器收到的 pred_len 必须是所有周期里的最大值
    assert seen and all(item[1] == 3 for item in seen)
    assert result["horizons"]["1d"]["samples"] == 4
    assert result["horizons"]["3d"]["samples"] == 4
    assert result["horizons"]["1d"]["coverage_86"] is not None


def test_backtest_horizon_history_skips_when_predictor_returns_empty() -> None:
    """预测器返回空路径时按跳过处理，不得抛异常。"""
    from src.services.kronos.horizon_validation import backtest_horizon_history

    def empty_predictor(history, pred_len, stock_code, stock_name=None):
        return {"base": pd.DataFrame(), "optimistic": None, "pessimistic": None}

    result = backtest_horizon_history(
        _history(), horizons=(1,), min_history=60, stride=5, max_windows=3,
        stock_code="TEST", predictor=empty_predictor,
    )
    assert result["success"] is True
    assert result["windows"] == 3
    assert result["skipped_windows"] == 3


def test_make_kronos_predictor_is_lazy_and_returns_callable() -> None:
    """构造 Kronos 预测器不得触发 torch 加载（未装 torch 的环境仍可导入本模块）。"""
    from src.services.kronos.horizon_validation import make_kronos_predictor

    predictor = make_kronos_predictor(model_type="kronos-mini", lookback=400)
    assert callable(predictor)


# ─────────────────────────────────────────────────────────────────────────────
# 原始记录导出：让「换一批股票结论就变」这类问题可事后归因
# ─────────────────────────────────────────────────────────────────────────────

def test_backtest_horizon_history_can_return_raw_records() -> None:
    """include_records 输出逐窗口明细，并带窗口截止日与位置。"""
    from src.services.kronos.horizon_validation import backtest_horizon_history

    result = backtest_horizon_history(
        _history(), horizons=(1, 3), min_history=60, stride=5, max_windows=4,
        stock_code="TEST", include_records=True,
    )
    records = result["records"]
    assert len(records) == 8  # 4 个窗口 × 2 个周期
    assert {record["horizon"] for record in records} == {1, 3}
    assert all(record["stock_code"] == "TEST" for record in records)
    assert all(record["as_of"] for record in records)
    assert len({record["cutoff_index"] for record in records}) == 4
    for record in records:
        assert "direction_hit" in record
        assert "actual_return_pct" in record
        assert "covered_86" in record
        assert record["vol_bucket"] and record["trend_bucket"]


def test_backtest_horizon_history_omits_records_by_default() -> None:
    """默认不导出明细，避免既有调用方拿到体积暴涨的返回值。"""
    from src.services.kronos.horizon_validation import backtest_horizon_history

    result = backtest_horizon_history(
        _history(), horizons=(1,), min_history=60, stride=5, max_windows=2, stock_code="TEST"
    )
    assert "records" not in result


def test_calibration_payload_inactive_when_coverage_incomplete() -> None:
    """残缺标定（大批股票被跳过）绝不能被判为可用。"""
    from scripts.calibrate_prediction_horizons import _is_payload_active

    # 2026-10-07 实测故障形态：180 只请求、24 只成功、留出集为空
    assert _is_payload_active(
        train_stocks=24, validation_stocks=0, requested=180, samples_total=996
    ) is False
    # 留出集为空时漂移不可算，同样不可用
    assert _is_payload_active(
        train_stocks=126, validation_stocks=0, requested=180, samples_total=5300
    ) is False
    # 覆盖不足 80%
    assert _is_payload_active(
        train_stocks=40, validation_stocks=20, requested=180, samples_total=1500
    ) is False
    # 样本总量过少
    assert _is_payload_active(
        train_stocks=126, validation_stocks=54, requested=180, samples_total=120
    ) is False
    # 正常形态
    assert _is_payload_active(
        train_stocks=126, validation_stocks=54, requested=180, samples_total=5300
    ) is True



