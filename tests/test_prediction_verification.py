# -*- coding: utf-8 -*-
"""Unit tests for prediction verification & feedback module."""

from __future__ import annotations

from datetime import date

from src.services.prediction_verification_service import (
    _as_date,
    classify_prediction_outcome,
    compute_prediction_stats,
    infer_prediction_direction,
)


class TestInferDirection:
    def test_bullish_hints(self) -> None:
        assert infer_prediction_direction("短线看涨，目标价 12 元") == "up"
        assert infer_prediction_direction("预计反弹上行") == "up"

    def test_bearish_hints(self) -> None:
        assert infer_prediction_direction("中线看空，注意回落风险") == "down"
        assert infer_prediction_direction("预计下跌") == "down"

    def test_range_hints(self) -> None:
        assert infer_prediction_direction("区间震荡为主") == "range"

    def test_empty_returns_none(self) -> None:
        assert infer_prediction_direction("") is None
        assert infer_prediction_direction(None) is None


class TestClassifyOutcome:
    def test_too_early_is_pending(self) -> None:
        today = date(2026, 8, 3)
        outcome = classify_prediction_outcome(
            prediction_date=today,
            anchor_price=100.0,
            verify_price=105.0,
            direction="up",
            verify_date=today,
        )
        assert outcome == "pending"

    def test_up_direction_hit(self) -> None:
        outcome = classify_prediction_outcome(
            prediction_date=date(2026, 7, 30),
            anchor_price=100.0,
            verify_price=103.0,
            direction="up",
            verify_date=date(2026, 8, 3),
        )
        assert outcome == "hit"

    def test_up_direction_miss_when_dropped(self) -> None:
        outcome = classify_prediction_outcome(
            prediction_date=date(2026, 7, 30),
            anchor_price=100.0,
            verify_price=98.0,
            direction="up",
            verify_date=date(2026, 8, 3),
        )
        assert outcome == "miss"

    def test_down_direction_hit(self) -> None:
        outcome = classify_prediction_outcome(
            prediction_date=date(2026, 7, 30),
            anchor_price=100.0,
            verify_price=97.0,
            direction="down",
            verify_date=date(2026, 8, 3),
        )
        assert outcome == "hit"

    def test_neutral_without_direction_uses_threshold(self) -> None:
        outcome = classify_prediction_outcome(
            prediction_date=date(2026, 7, 30),
            anchor_price=100.0,
            verify_price=101.5,
            direction=None,
            verify_date=date(2026, 8, 3),
        )
        assert outcome == "hit"

    def test_invalid_prices_pending(self) -> None:
        outcome = classify_prediction_outcome(
            prediction_date=date(2026, 7, 30),
            anchor_price=0.0,
            verify_price=101.0,
            direction="up",
            verify_date=date(2026, 8, 3),
        )
        assert outcome == "pending"


class TestComputeStats:
    def test_stats_basic(self) -> None:
        outcomes = [
            {"hit_status": "hit", "direction": "up", "direction_correct": True},
            {"hit_status": "miss", "direction": "down", "direction_correct": False},
            {"hit_status": "pending", "direction": None, "direction_correct": None},
        ]
        stats = compute_prediction_stats(outcomes)
        assert stats["total"] == 3
        assert stats["verified"] == 2
        assert stats["hit"] == 1
        assert stats["miss"] == 1
        assert stats["pending"] == 1
        assert stats["hit_rate"] == 50.0
        # 两条有方向预测中 1 条方向正确（up hit 正确、down miss 错误）
        assert stats["direction_accuracy"] == 50.0

    def test_stats_empty(self) -> None:
        stats = compute_prediction_stats([])
        assert stats["total"] == 0
        assert stats["hit_rate"] == 0.0
        assert stats["direction_accuracy"] is None


class TestAsDate:
    def test_iso_string(self) -> None:
        assert _as_date("2026-08-03T00:00:00") == date(2026, 8, 3)

    def test_zulu_string(self) -> None:
        assert _as_date("2026-08-03T00:00:00Z") == date(2026, 8, 3)

    def test_invalid(self) -> None:
        assert _as_date("not-a-date") is None


class TestInferDirectionNegation:
    """否定前缀与多空并存句式不应被朴素子串匹配误判。"""

    def test_negated_bullish_not_up(self) -> None:
        assert infer_prediction_direction("预计不涨") != "up"
        assert infer_prediction_direction("不看好后市") != "up"

    def test_negated_bearish_not_down(self) -> None:
        assert infer_prediction_direction("预计不跌") != "down"
        assert infer_prediction_direction("下方支撑较强，不易下跌") != "down"

    def test_mixed_sentiment_is_range(self) -> None:
        assert infer_prediction_direction("多空分歧，看涨看跌声音并存") == "range"

    def test_dominant_direction_wins(self) -> None:
        assert infer_prediction_direction("短线看涨，中线同样看多，趋势明确") == "up"
        assert infer_prediction_direction("短线看空，中线也看空，注意风险") == "down"

    def test_strong_bullish_phrases(self) -> None:
        assert infer_prediction_direction("强烈看涨，突破在即") == "up"
        assert infer_prediction_direction("预计大跌，注意风险") == "down"


class TestClassifyRangeOutcome:
    def test_range_hit_within_band(self) -> None:
        outcome = classify_prediction_outcome(
            prediction_date=date(2026, 7, 30),
            anchor_price=100.0,
            verify_price=100.3,
            direction="range",
            verify_date=date(2026, 8, 3),
        )
        assert outcome == "hit"

    def test_range_miss_beyond_threshold(self) -> None:
        outcome = classify_prediction_outcome(
            prediction_date=date(2026, 7, 30),
            anchor_price=100.0,
            verify_price=103.0,
            direction="range",
            verify_date=date(2026, 8, 3),
        )
        assert outcome == "miss"

    def test_range_pending_between_band_and_threshold(self) -> None:
        outcome = classify_prediction_outcome(
            prediction_date=date(2026, 7, 30),
            anchor_price=100.0,
            verify_price=100.7,
            direction="range",
            verify_date=date(2026, 8, 3),
        )
        assert outcome == "pending"


class TestTradingDayGating:
    def test_weekend_not_counted_as_trading_day(self) -> None:
        # 周五预测，周一验证：仅 1 个交易日
        outcome = classify_prediction_outcome(
            prediction_date=date(2026, 8, 7),
            anchor_price=100.0,
            verify_price=103.0,
            direction="up",
            verify_date=date(2026, 8, 10),
            use_trading_days=True,
            market="cn",
        )
        assert outcome == "hit"

    def test_two_trading_days_required_pending(self) -> None:
        outcome = classify_prediction_outcome(
            prediction_date=date(2026, 8, 7),
            anchor_price=100.0,
            verify_price=103.0,
            direction="up",
            verify_date=date(2026, 8, 10),
            use_trading_days=True,
            market="cn",
            min_verify_days=2,
        )
        assert outcome == "pending"

    def test_holiday_not_counted(self) -> None:
        # 国庆假期 10-01/10-02 休市，10-08 才是下一个交易日
        outcome = classify_prediction_outcome(
            prediction_date=date(2026, 9, 30),
            anchor_price=100.0,
            verify_price=103.0,
            direction="up",
            verify_date=date(2026, 10, 2),
            use_trading_days=True,
            market="cn",
        )
        assert outcome == "pending"
