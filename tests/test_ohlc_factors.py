# -*- coding: utf-8 -*-
"""预测 OHLC 技术因子层单测：口径对齐、边界退化与有界 bias（离线纯计算）。"""

from __future__ import annotations

from src.services.ohlc_factors import (
    _stdev_p,
    _wilder_atr,
    compute_technical_factors,
    normalize_ohlcv,
)


def _bars(n: int = 60, step: float = 0.2) -> list:
    bars = []
    price = 100.0
    for index in range(n):
        open_ = price
        close = open_ + step
        bars.append({
            "date": f"2026-{1 + index // 28:02d}-{1 + index % 28:02d}",
            "open": open_,
            "high": max(open_, close) + 0.8,
            "low": min(open_, close) - 0.6,
            "close": close,
            "volume": 1000.0 + index * 10,
        })
        price = close
    return bars


class TestNormalize:
    def test_keeps_volume_and_drops_broken_rows(self) -> None:
        rows = normalize_ohlcv([
            {"open": 10, "high": 11, "low": 9, "close": 10.5, "volume": 100},
            {"open": 10, "high": 11, "low": 9, "close": None, "volume": 100},
            {"open": 10, "high": 11, "low": 9, "close": 10.4},  # 无 volume
        ])
        assert len(rows) == 2
        assert rows[0]["volume"] == 100.0
        assert rows[1]["volume"] == 0.0  # 不伪造成交量

    def test_negative_volume_clamped(self) -> None:
        rows = normalize_ohlcv([{"open": 10, "high": 11, "low": 9, "close": 10.5, "volume": -5}])
        assert rows[0]["volume"] == 0.0


class TestCanonicalHelpers:
    def test_stdev_is_population_ddof0(self) -> None:
        assert _stdev_p([1.0, 3.0]) == 1.0  # 样本标准差会是 sqrt(2)

    def test_wilder_atr_smooths(self) -> None:
        bars = normalize_ohlcv(_bars(40))
        atr = _wilder_atr(bars, 14)
        assert atr is not None and atr > 0
        assert _wilder_atr(bars[:10], 14) is None


class TestFactors:
    def test_full_factor_set_on_uptrend(self) -> None:
        factors = compute_technical_factors(_bars())
        assert factors["available"] is True
        assert factors["bars_used"] == 60
        assert factors["ma"]["alignment"] == "bullish"
        assert factors["ma"]["values"]["ma30"] is not None
        assert factors["ma"]["deviation_pct"]["ma20"] is not None
        assert factors["ma"]["slope"]["ma20"] is not None
        assert factors["bollinger"]["available"] is True
        assert 0.0 <= factors["bollinger"]["pct_b"] <= 1.5
        assert factors["bollinger"]["bandwidth_pct"] >= 0
        assert factors["volume"]["available"] is True
        assert factors["volume"]["ratio_5d"] is not None
        assert factors["trend"]["atr_pct"] is not None
        assert factors["candle"]["swing_high"] >= factors["candle"]["swing_low"]

    def test_bias_is_bounded(self) -> None:
        bias = compute_technical_factors(_bars())["bias"]
        assert -1.2 <= bias["mean_reversion_pct"] <= 1.2
        assert 0.2 <= bias["drift_damping"] <= 0.55
        assert 0.7 <= bias["wick_scale"] <= 1.35
        assert -0.2 <= bias["confidence_delta"] <= 0.2
        assert bias["support"] <= bias["resistance"]

    def test_no_volume_degrades_volume_only(self) -> None:
        bars = [{k: v for k, v in b.items() if k != "volume"} for b in _bars()]
        factors = compute_technical_factors(bars)
        assert factors["ma"]["alignment"] == "bullish"
        assert factors["bollinger"]["available"] is True
        assert factors["volume"]["available"] is False
        assert factors["volume"]["state"] == "unknown"
        assert factors["volume"]["divergence"] == "none"

    def test_insufficient_bars(self) -> None:
        factors = compute_technical_factors(_bars()[:1])
        assert factors["available"] is False
        assert "bias" not in factors

    def test_bearish_alignment_on_downtrend(self) -> None:
        factors = compute_technical_factors(_bars(step=-0.6))
        assert factors["ma"]["alignment"] == "bearish"
        assert factors["ma"]["deviation_pct"]["ma20"] < 0

    def test_dimension_hints_match_quant_lab_dimensions(self) -> None:
        hints = compute_technical_factors(_bars())["dimension_hints"]
        assert set(hints) == {"trend", "momentum", "volume", "volatility"}

    def test_signals_expose_rule_labels(self) -> None:
        signals = compute_technical_factors(_bars())["signals"]
        assert signals["ma_alignment_cn"] in ("多头排列", "空头排列", "交织震荡")
        assert signals["boll_state_cn"] in ("布林收口", "布林开口", "带宽正常", "unknown")
