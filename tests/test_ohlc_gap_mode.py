# -*- coding: utf-8 -*-
"""OHLC 缺口行为门控接入测试（默认关闭 + 有界位移）。"""

from src.services.ohlc_forecast import build_ohlc_forecast, validate_ohlc


def _bars_with_gap(count=30):
    closes = [100.0 + 0.2 * index for index in range(count)]
    bars = []
    for index, close in enumerate(closes):
        prev = closes[index - 1] if index else close
        bars.append({
            "date": f"2026-01-{index + 1:02d}",
            "open": prev,
            "high": max(prev, close) * 1.005,
            "low": min(prev, close) * 0.995,
            "close": close,
            "volume": 10000 + index,
        })
    prev_close = closes[-2]
    bars[-1].update({
        "open": round(prev_close * 0.95, 2),
        "high": round(prev_close * 1.01, 2),
        "low": round(prev_close * 0.94, 2),
        "close": round(prev_close * 1.005, 2),
    })
    return bars


def test_gap_mode_defaults_off_and_leaves_output_unchanged(monkeypatch):
    monkeypatch.delenv("OHLC_GAP_AWARE", raising=False)
    bars = _bars_with_gap()
    default = build_ohlc_forecast(bars, code="600519")
    explicit_off = build_ohlc_forecast(bars, code="600519", gap_mode="off")
    assert "gap" not in default
    assert "+gap" not in default["method"]
    for key in ("open", "high", "low", "close", "change_pct", "range_pct"):
        assert default[key] == explicit_off[key]


def test_gap_mode_applies_bounded_shift_and_keeps_ohlc_contract():
    bars = _bars_with_gap()
    on = build_ohlc_forecast(bars, code="600519", gap_mode="on")
    assert on["gap"]["applied"] is True
    assert on["gap"]["direction"] == "down"
    assert "+gap" in on["method"]
    assert abs(on["gap"]["shift_pct"]) <= 0.12 * on["inputs"]["atr_pct"] + 1e-3
    assert validate_ohlc(on) == []


def test_gap_mode_honors_env_switch(monkeypatch):
    monkeypatch.setenv("OHLC_GAP_AWARE", "true")
    result = build_ohlc_forecast(_bars_with_gap(), code="600519")
    assert result["gap"]["applied"] is True
    assert "+gap" in result["method"]
