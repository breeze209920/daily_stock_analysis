# -*- coding: utf-8 -*-

from __future__ import annotations

from api.v1.endpoints.tracked_prediction import (
    _evaluate_horizon_forecasts,
    _horizon_summary,
)


def test_evaluate_horizon_forecasts_tracks_direction_error_and_coverage() -> None:
    prediction = {
        "prediction_date": "2026-09-20T10:00:00",
        "prediction_price": 10.0,
        "payload": {
            "horizon_forecasts": {
                "3d": {
                    "pred_close": 10.3,
                    "change_pct": 3.0,
                    "interval_low": 9.8,
                    "interval_high": 10.5,
                    "confidence": 55,
                }
            }
        },
    }
    bars = [
        {"date": "2026-09-21", "close": 10.1},
        {"date": "2026-09-22", "close": 10.2},
        {"date": "2026-09-23", "close": 10.4},
    ]
    result = _evaluate_horizon_forecasts(prediction, bars)
    assert result["3"]["actual_close"] == 10.4
    assert result["3"]["direction_hit"] is True
    assert result["3"]["covered_86"] is True
    assert result["3"]["price_error_pct"] < 0

    summary = _horizon_summary([{"payload": {"verification": {"horizons": result}}}])
    assert summary["3d"]["samples"] == 1
    assert summary["3d"]["direction_accuracy"] == 100.0
    assert summary["3d"]["coverage_86"] == 100.0


def test_evaluate_horizon_forecasts_requires_enough_future_bars() -> None:
    prediction = {
        "prediction_date": "2026-09-20",
        "prediction_price": 10.0,
        "payload": {
            "horizon_forecasts": {
                "5d": {"pred_close": 10.5, "change_pct": 5, "interval_low": 9.8, "interval_high": 10.8}
            }
        },
    }
    assert _evaluate_horizon_forecasts(prediction, [{"date": "2026-09-21", "close": 10.1}]) == {}
