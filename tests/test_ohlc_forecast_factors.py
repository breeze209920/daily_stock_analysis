# -*- coding: utf-8 -*-
"""build_ohlc_forecast 的 v2 技术因子接线契约（含 v1/off 可回退性）。"""

from __future__ import annotations

from src.services.ohlc_forecast import build_ohlc_forecast


def _daily(n: int = 80, step: float = 0.35) -> list:
    bars = []
    price = 100.0
    for index in range(n):
        open_ = price
        close = open_ + step
        bars.append({
            "date": f"2026-{1 + index // 28:02d}-{1 + index % 28:02d}",
            "open": open_,
            "high": max(open_, close) + 0.9,
            "low": min(open_, close) - 0.7,
            "close": close,
            "volume": 2000.0 + index * 25,
        })
        price = close
    return bars


class TestFactorWiring:
    def test_off_mode_matches_legacy_v1_exactly(self) -> None:
        """factor_mode='off' 时四价、inputs、置信度逐字段回到旧口径（可回滚）。"""
        off = build_ohlc_forecast(_daily(), {"score": 70, "action": "buy"},
                                  code="600519", factor_mode="off")
        assert off["method"] == "reasoning-ohlc-calibration-v1"
        assert off["factor_adjustment"]["mode"] == "off"
        assert off["factor_adjustment"]["drift_damping"] == 1.0
        assert off["factor_adjustment"]["mean_reversion_pct"] == 0.0
        assert off["factor_adjustment"]["wick_scale"] == 1.0
        assert off["factors"]["available"] is False
        assert off["valid"] is True

        # 旧口径的漂移公式可复算：0.35*动量 + 0.65*推理倾向，无衰减无回归
        expected = (0.35 * off["inputs"]["momentum_pct"]
                    + 0.65 * off["reasoning"]["total_tilt_pct"])
        assert off["inputs"]["drift_pct"] == round(max(-6.0, min(6.0, expected)), 3)

    def test_on_mode_exposes_factors_and_bounded_adjustment(self) -> None:
        forecast = build_ohlc_forecast(_daily(), {"score": 70, "action": "buy"}, code="600519")
        assert forecast["method"] == "reasoning-ohlc-calibration-v2-factors"
        factors = forecast["factors"]
        assert factors["available"] is True
        assert factors["bars_used"] == 80
        assert factors["ma"]["alignment"] == "bullish"
        assert factors["bollinger"]["available"] is True
        assert factors["volume"]["available"] is True
        assert set(factors["dimension_hints"]) == {"trend", "momentum", "volume", "volatility"}

        adj = forecast["factor_adjustment"]
        assert adj["mode"] == "on"
        assert 0.2 <= adj["drift_damping"] <= 0.55
        assert -1.2 <= adj["mean_reversion_pct"] <= 1.2
        assert 0.7 <= adj["wick_scale"] <= 1.35
        assert forecast["valid"] is True, forecast["issues"]

    def test_factors_actually_damp_drift(self) -> None:
        """同一批 bars 下，on 的漂移绝对值不超过 off（结构性收敛生效）。"""
        bars = _daily()
        off = build_ohlc_forecast(bars, {"score": 90, "action": "strong_buy"},
                                  code="600519", factor_mode="off")
        on = build_ohlc_forecast(bars, {"score": 90, "action": "strong_buy"}, code="600519")
        assert abs(on["inputs"]["drift_pct"]) < abs(off["inputs"]["drift_pct"])
        assert on["factor_adjustment"]["base_drift_pct"] != 0.0

    def test_reasoning_direction_still_matters(self) -> None:
        """因子收敛不能抹掉推理方向：强多头的收盘仍高于强空头。"""
        bars = _daily()
        bull = build_ohlc_forecast(bars, {"score": 95, "action": "strong_buy"}, code="600519")
        bear = build_ohlc_forecast(bars, {"score": 5, "action": "strong_sell"}, code="600519")
        assert bull["close"] > bear["close"]

    def test_no_volume_data_does_not_break_forecast(self) -> None:
        bars = [{k: v for k, v in b.items() if k != "volume"} for b in _daily()]
        forecast = build_ohlc_forecast(bars, {"score": 50}, code="600519")
        assert forecast["valid"] is True
        assert forecast["factors"]["volume"]["available"] is False
        assert forecast["factors"]["ma"]["alignment"] == "bullish"

    def test_short_history_degrades_gracefully(self) -> None:
        forecast = build_ohlc_forecast(_daily()[:3], {"score": 50}, code="600519")
        assert forecast["valid"] is True
        assert forecast["factors"]["bars_used"] == 3
        assert forecast["factor_adjustment"]["wick_scale"] == 1.0

    def test_market_anchor_still_applies_with_factors(self) -> None:
        # 与既有 test_market_index_is_the_core_anchor 同参：40 根、大盘涨幅更大
        stock, market = _daily(40, step=0.1), _daily(40, step=2.0)
        solo = build_ohlc_forecast(stock, {"score": 50}, code="600519")
        anchored = build_ohlc_forecast(stock, {"score": 50}, code="600519",
                                       market_bars=market, market_code="SH000001")
        assert anchored["market"]["available"] is True
        assert anchored["inputs"]["atr_pct"] > solo["inputs"]["atr_pct"]
        assert anchored["valid"] is True
