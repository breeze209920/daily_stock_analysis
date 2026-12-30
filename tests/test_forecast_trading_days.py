# -*- coding: utf-8 -*-
"""预测未来分析：交易日语义（跳过周末/节假日）测试。"""


import numpy as np
import pandas as pd

from api.v1.schemas.analysis import ForecastResponse
from src.services.kronos.deterministic import _format_output
from src.services.kronos.service import _make_trading_timestamps, _theoretical_sigma_rel

_WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def _fmt(ts) -> str:
    d = ts.date()
    return f"{d} {_WEEKDAY_CN[d.weekday()]}"


def test_make_trading_timestamps_skips_weekend():
    # 2026-08-07 为周五：未来 3 个交易日应为 周一/周二/周三
    last = pd.Timestamp("2026-08-07")
    ts = _make_trading_timestamps(last, 3, market="cn")
    assert len(ts) == 3
    assert [_fmt(t) for t in ts] == ["2026-08-10 周一", "2026-08-11 周二", "2026-08-12 周三"]


def test_make_trading_timestamps_skips_holiday_fallback():
    # 非交易日（如周六）作为 last_date 时，从下一自然日开始找交易日
    last = pd.Timestamp("2026-08-08")  # 周六
    ts = _make_trading_timestamps(last, 2, market="cn")
    assert len(ts) == 2
    assert ts[0].date().weekday() < 5  # 首个预测日必须是工作日


def _stub_helpers():
    class _Report:
        consensus_score = 80
        consensus_detail = "stub"
        market_regime = "choppy"
        regime_risk_level = "normal"
        data_anomalies = []
        data_quality_score = 90
        reliable_horizon = 2
        adjusted_confidence = 70

    def _quality(*_a, **_k):
        return _Report()

    return {
        "bands": lambda point_close, days_ahead, ewma_vol, sample_std_pct: (point_close * 1.02, point_close * 0.98, point_close * 1.05, point_close * 0.95),
        "summary": lambda last_close, base_df, dispersion_pct=None: {"direction": "up", "confidence": 70},
        "turn_points": lambda closes, last_close: [False] * len(closes),
        "ewma_vol": lambda closes: 0.01,
        "timestamps": _make_trading_timestamps,
        "prob_up": lambda *a, **k: [0.6] * len(a[1]),
        "market": lambda code: "cn",
        "quality": _quality,
        # 区间与逐根概率共用同一份 σ（2026-10-15 起 _format_output 会取这个键）；
        # 桩件此前漏了它，导致该用例在 `_format_output` 里 KeyError。
        "sigma_rel": _theoretical_sigma_rel,
    }


def test_format_output_includes_next_trading_date():
    n = 6
    hist_dates = pd.date_range("2026-07-27", periods=n, freq="B")  # 周一至周六？B=freq 工作日
    df = pd.DataFrame(
        {
            "timestamps": hist_dates,
            "open": np.linspace(100, 106, n),
            "high": np.linspace(101, 107, n),
            "low": np.linspace(99, 105, n),
            "close": np.linspace(100.5, 106.5, n),
            "volume": [1000] * n,
        }
    )
    base_df = pd.DataFrame(
        {
            "open": [107.0, 108.0, 109.0],
            "high": [108.0, 109.0, 110.0],
            "low": [106.0, 107.0, 108.0],
            "close": [107.5, 108.5, 109.5],
            "volume": [1000, 1000, 1000],
        }
    )

    result = _format_output(
        stock_code="600519",
        stock_name="贵州茅台",
        df=df,
        base_df=base_df,
        upper_df=None,
        lower_df=None,
        data_source="stub",
        model_type="engine-v3",
        engine_tier="engine",
        degraded_reason="",
        ai_judgment="",
        helpers=_stub_helpers(),
        pred_len=3,
    )

    assert result["success"] is True
    assert result["next_trading_date"] == result["predicted_data"][0]["date"]
    # 下一交易日必须是工作日（跳过周末）
    nd = pd.Timestamp(result["next_trading_date"])
    assert nd.weekday() < 5


def test_format_output_uses_each_targets_cap_for_multiday_bands():
    n = 6
    hist_dates = pd.date_range("2026-07-27", periods=n, freq="B")
    df = pd.DataFrame(
        {
            "timestamps": hist_dates,
            "open": [100.0] * n,
            "high": [107.0] * n,
            "low": [99.0] * n,
            "close": [106.5] * n,
            "volume": [1000] * n,
        }
    )
    base_df = pd.DataFrame(
        {
            "open": [106.5] * 3,
            "high": [107.0] * 3,
            "low": [106.0] * 3,
            "close": [106.5] * 3,
            "volume": [1000] * 3,
        }
    )
    helpers = _stub_helpers()
    helpers["bands"] = lambda point_close, days_ahead, ewma_vol, sample_std_pct, **kwargs: (
        point_close * 20.0,
        point_close * 0.01,
        point_close * 30.0,
        point_close * 0.005,
    )

    result = _format_output(
        stock_code="301686",
        stock_name="测试股票",
        df=df,
        base_df=base_df,
        upper_df=None,
        lower_df=None,
        data_source="stub",
        model_type="engine-v3",
        engine_tier="engine",
        degraded_reason="",
        ai_judgment="",
        helpers=helpers,
        pred_len=3,
        apply_price_limit=False,
        daily_max_pcts=[30.0, 20.0, 20.0],
    )

    lower_envelope = 106.5
    upper_envelope = 106.5
    for idx, bar in enumerate(result["predicted_data"]):
        cap = [30.0, 20.0, 20.0][idx] / 100.0
        lower_envelope *= 1.0 - cap
        upper_envelope *= 1.0 + cap
        assert bar["lower_bound_95"] >= lower_envelope - 1e-6
        assert bar["upper_bound_95"] <= upper_envelope + 1e-6
        assert bar["lower_bound_95"] <= bar["close"] <= bar["upper_bound_95"]


def test_forecast_response_schema_accepts_next_trading_date():
    resp = ForecastResponse(
        success=True,
        stock_code="600519",
        next_trading_date="2026-08-10",
    )
    assert resp.next_trading_date == "2026-08-10"
