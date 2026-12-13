# -*- coding: utf-8 -*-
"""次日方向信号层契约：状态校准、置信分层、与四价精度解耦、评估口径打通。"""

from __future__ import annotations

from src.services.ohlc_direction import (
    HIGH_SCORE_THRESHOLD,
    PROBABILITY_CAP,
    PROBABILITY_FLOOR,
    build_direction_signal,
)
from src.services.ohlc_forecast import (
    build_ohlc_forecast,
    summarize_deviation,
    verify_forecast,
)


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


def _forecast_stub(**overrides) -> dict:
    """构造一份最小回执，便于精确控制因子状态。"""
    stub = {
        "change_pct": 0.4,
        "confidence": {"level": "中", "score": 0.6},
        "reasoning": {"score": 50.0},
        "factors": {
            "signals": {"near_swing_low": False},
            "bollinger": {"pct_b": 0.6},
            "ma": {"ma20_deviation_pct": 0.5},
        },
    }
    stub.update(overrides)
    return stub


class TestDirectionSignal:
    def test_neutral_state_uses_four_price_direction(self) -> None:
        signal = build_direction_signal(_forecast_stub(change_pct=0.4))
        assert signal["available"] is True
        assert signal["label"] == "up"
        assert signal["base_label"] == "up"
        assert signal["calibration"]["state"] == "neutral"
        assert signal["calibration"]["applied"] is False
        assert signal["abstain"] is False

    def test_high_score_zone_applies_reversal_calibration(self) -> None:
        """高分区看涨外推两段稳定失效 → 反向校准为偏空，但不建议按方向行动。"""
        stub = _forecast_stub(
            change_pct=0.4,
            reasoning={"score": HIGH_SCORE_THRESHOLD + 10},
        )
        signal = build_direction_signal(stub)
        assert signal["calibration"]["high_score_zone"] is True
        assert signal["calibration"]["reversal_risk"] is True
        assert signal["calibration"]["state"] == "high_score_reversal"
        assert signal["label"] == "down"
        assert signal["base_label"] == "up"
        assert signal["actionable"] is False
        assert any("反向校准" in item for item in signal["calibration"]["reasons"])

    def test_low_zone_is_not_reversed(self) -> None:
        """低位/超跌是两段稳定优势状态，不能被高分区规则一起翻掉。"""
        stub = _forecast_stub(
            change_pct=-0.3,
            reasoning={"score": HIGH_SCORE_THRESHOLD + 10},
            factors={
                "signals": {"near_swing_low": True},
                "bollinger": {"pct_b": 0.1},
                "ma": {"ma20_deviation_pct": -3.0},
            },
        )
        signal = build_direction_signal(stub)
        assert signal["calibration"]["low_zone"] is True
        assert signal["calibration"]["reversal_risk"] is False
        assert signal["label"] == signal["base_label"] == "down"
        assert signal["calibration"]["state"] == "low_zone"

    def test_off_mode_falls_back_to_four_price(self) -> None:
        stub = _forecast_stub(change_pct=-0.2, reasoning={"score": 95.0})
        off = build_direction_signal(stub, mode="off")
        assert off["mode"] == "off"
        assert off["label"] == off["base_label"] == "down"
        assert off["calibration"]["applied"] is False
        assert off["calibration"]["reversal_risk"] is False

    def test_probability_is_bounded_and_evidence_is_honest(self) -> None:
        cases = [
            _forecast_stub(change_pct=2.0, reasoning={"score": 99.0}),
            _forecast_stub(change_pct=-2.0),
            _forecast_stub(change_pct=0.0),
        ]
        for stub in cases:
            signal = build_direction_signal(stub)
            assert PROBABILITY_FLOOR <= signal["probability"] <= PROBABILITY_CAP
            assert signal["evidence"]["always_down_hit_rate_pct"] > 50
            assert "经验频率" in signal["evidence"]["note"]

    def test_missing_inputs_degrade_gracefully(self) -> None:
        signal = build_direction_signal({})
        assert signal["available"] is True
        assert signal["label"] in ("up", "down", "neutral")
        assert signal["calibration"]["state"] == "neutral"


class TestDirectionWiring:
    def test_direction_does_not_change_four_prices(self) -> None:
        """方向层与四价精度解耦：on/off 的四价、inputs、置信度逐字段一致。"""
        bars = _daily()
        on = build_ohlc_forecast(bars, {"score": 90, "action": "strong_buy"}, code="600519")
        off = build_ohlc_forecast(bars, {"score": 90, "action": "strong_buy"}, code="600519",
                                  direction_mode="off")
        for key in ("open", "high", "low", "close", "change_pct", "range_pct", "valid", "issues"):
            assert on[key] == off[key]
        assert on["inputs"] == off["inputs"]
        assert on["confidence"] == off["confidence"]
        assert on["direction"]["mode"] == "on"
        assert off["direction"]["mode"] == "off"
        assert off["direction"]["label"] == off["direction"]["base_label"]

    def test_verification_prefers_explicit_direction(self) -> None:
        """显式方向优先于四价反推，且置信度带入校验结果供分层汇总。"""
        forecast = {
            "prev_close": 100.0, "open": 100.2, "high": 101.0, "low": 99.5, "close": 100.5,
            "direction": {
                "available": True, "label": "down", "abstain": False,
                "confidence": {"level": "低", "score": 0.42},
            },
        }
        # 四价隐含看涨，显式方向看跌；实际大跌 → 显式方向命中
        result = verify_forecast(forecast, {"open": 100.0, "high": 100.1, "low": 96.0, "close": 96.5})
        assert result["direction_source"] == "direction_signal"
        assert result["direction_ok"] is True
        assert result["direction_label"] == "down"
        assert result["confidence_level"] == "低"
        assert result["predicted_change_pct"] == 0.5
        assert result["actual_change_pct"] == -3.5

    def test_abstain_excluded_from_hit_rate(self) -> None:
        forecast = {
            "prev_close": 100.0, "open": 100.2, "high": 101.0, "low": 99.5, "close": 100.5,
            "direction": {"available": True, "label": "neutral", "abstain": True,
                          "confidence": {"level": "低"}},
        }
        result = verify_forecast(forecast, {"open": 100.0, "high": 100.1, "low": 96.0, "close": 96.5})
        assert result["direction_ok"] is None
        assert result["direction_abstain"] is True
        assert result["direction_label"] == "neutral"

    def test_legacy_forecast_still_uses_four_price(self) -> None:
        result = verify_forecast(
            {"prev_close": 100.0, "open": 100.2, "high": 102.0, "low": 99.5, "close": 101.5},
            {"open": 100.3, "high": 101.8, "low": 99.6, "close": 101.2},
        )
        assert result["direction_source"] == "four_price"
        assert result["direction_ok"] is True

    def test_summary_reports_coverage_and_baselines(self) -> None:
        rows = [
            verify_forecast(
                {"prev_close": 100, "open": 100, "high": 101, "low": 99, "close": 100.5,
                 "direction": {"available": True, "label": "up", "abstain": False,
                               "confidence": {"level": "中"}}},
                {"open": 100, "high": 101, "low": 99, "close": 101.4},
            ),
            verify_forecast(
                {"prev_close": 100, "open": 100, "high": 101, "low": 99, "close": 100.5,
                 "direction": {"available": True, "label": "down", "abstain": False,
                               "confidence": {"level": "低"}}},
                {"open": 100, "high": 101, "low": 99, "close": 98.6},
            ),
            verify_forecast(
                {"prev_close": 100, "open": 100, "high": 101, "low": 99, "close": 100.5,
                 "direction": {"available": True, "label": "neutral", "abstain": True,
                               "confidence": {"level": "低"}}},
                {"open": 100, "high": 101, "low": 99, "close": 99.2},
            ),
        ]
        summary = summarize_deviation(rows)
        diag = summary["direction_diagnostics"]
        assert summary["direction_hit_rate_pct"] == 100.0
        assert diag["effective_days"] == 3
        assert diag["covered"] == 2
        assert diag["abstained"] == 1
        assert diag["coverage_pct"] == 66.67
        assert diag["always_up_hit_rate_pct"] == 33.33
        assert diag["always_down_hit_rate_pct"] == 66.67
        assert diag["hit_rate_by_confidence"] == {"中": 100.0, "低": 100.0}
        assert diag["hit_rate_by_source"] == {"direction_signal": 100.0}
