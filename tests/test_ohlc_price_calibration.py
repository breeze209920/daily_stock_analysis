# -*- coding: utf-8 -*-
"""四价点估计校准（收盘漂移收缩 + 开盘缺口收敛）契约测试。"""

from __future__ import annotations

import pytest

from src.services.ohlc_forecast import (
    DRIFT_CALIBRATION_SCALE,
    build_ohlc_forecast,
    validate_ohlc,
)


def _daily(n: int = 60, step: float = 0.35, base: float = 100.0) -> list:
    bars = []
    price = base
    for index in range(n):
        open_ = price
        close = open_ + step
        bars.append({
            "date": f"2026-{1 + index // 28:02d}-{1 + index % 28:02d}",
            "open": open_,
            "high": max(open_, close) + 0.6,
            "low": min(open_, close) - 0.6,
            "close": close,
            "volume": 1500.0 + index * 20,
        })
        price = close
    return bars


def _flat(price: float = 2.0, n: int = 40) -> list:
    return [
        {
            "date": f"2026-{1 + index // 28:02d}-{1 + index % 28:02d}",
            "open": price,
            "high": price + 0.01,
            "low": price - 0.01,
            "close": price,
            "volume": 1000.0,
        }
        for index in range(n)
    ]


class TestPriceCalibration:
    def test_on_mode_shrinks_close_drift_and_keeps_ohlc_valid(self) -> None:
        bars = _daily()
        on = build_ohlc_forecast(bars, {"score": 80, "action": "buy"}, code="600519")
        off = build_ohlc_forecast(
            bars, {"score": 80, "action": "buy"}, code="600519", calibration_mode="off"
        )
        assert on["price_calibration"]["mode"] == "on"
        assert off["price_calibration"]["mode"] == "off"
        # inputs.drift_pct 保留校准前漂移信号（既有契约），真正作用到收盘的是 applied_drift_pct
        assert on["inputs"]["drift_pct"] == off["inputs"]["drift_pct"]
        assert on["price_calibration"]["applied_drift_pct"] == pytest.approx(
            off["inputs"]["drift_pct"] * DRIFT_CALIBRATION_SCALE, abs=1e-3
        )
        assert abs(on["close"] - on["prev_close"]) < abs(off["close"] - off["prev_close"])
        assert validate_ohlc(on) == []
        assert validate_ohlc(off) == []

    def test_off_mode_restores_legacy_gap_formula(self) -> None:
        bars = _daily()
        off = build_ohlc_forecast(bars, {"score": 70, "action": "buy"}, code="600519",
                                  calibration_mode="off")
        body = (bars[-1]["close"] - bars[-1]["open"]) / max(bars[-1]["open"], 0.01) * 100
        atr = off["inputs"]["atr_pct"]
        drift = off["inputs"]["drift_pct"]
        expected_gap = max(-0.45 * atr, min(0.45 * atr, drift * 0.3 + body * 0.2))
        assert off["inputs"]["gap_pct"] == pytest.approx(expected_gap, abs=1e-3)
        assert off["price_calibration"]["applied_drift_pct"] == pytest.approx(drift, abs=1e-3)

    def test_on_mode_gap_uses_only_shrunk_drift_term(self) -> None:
        bars = _daily()
        on = build_ohlc_forecast(bars, {"score": 70, "action": "buy"}, code="600519")
        drift = on["inputs"]["drift_pct"]
        atr = on["inputs"]["atr_pct"]
        expected_gap = max(-0.45 * atr, min(0.45 * atr, drift * 0.05))
        assert on["inputs"]["gap_pct"] == pytest.approx(expected_gap, abs=1e-3)

    def test_env_switch_rolls_back_to_legacy(self, monkeypatch) -> None:
        monkeypatch.setenv("OHLC_PRICE_CALIBRATION", "off")
        forecast = build_ohlc_forecast(_daily(), {"score": 70, "action": "buy"}, code="600519")
        assert forecast["price_calibration"]["mode"] == "off"
        assert forecast["price_calibration"]["drift_scale"] == 1.0

    def test_direction_keeps_drift_sign_when_close_rounds_flat(self) -> None:
        """校准后微小漂移在分位舍入成平：方向仍跟随漂移符号，不被误读为看跌。"""
        bars = _flat()
        on = build_ohlc_forecast(bars, {"score": 51}, code="600519", factor_mode="off")
        off = build_ohlc_forecast(bars, {"score": 51}, code="600519", factor_mode="off",
                                  calibration_mode="off")
        assert on["inputs"]["drift_pct"] > 0
        assert on["change_pct"] == 0.0  # 0.15 收缩后价格四舍五入回到昨收
        assert on["direction"]["base_label"] == "up"
        # 关闭校准保持旧口径：四价隐含为平（change_pct=0）时沿用旧行为
        assert off["direction"]["base_label"] == "down"
