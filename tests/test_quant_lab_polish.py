# -*- coding: utf-8 -*-
"""打磨项单测：横截面 TOP 选股、趋势延长离场、ATR 追踪止损。"""

from __future__ import annotations

import math

import pytest

from src.quant_lab.cross_section import (
    Candidate,
    rank_candidates,
    score_candidate,
)
from src.quant_lab.risk_gate import Position, evaluate_exit
from src.quant_lab.symbol_baselines import estimate_baseline, per_symbol_thresholds
from tests.test_quant_lab_risk_first import make_frame


def candidate(code: str, score: float, trend: float, *, action: str = "buy",
              atr: float = 2.0, atr_p50: float = 2.0) -> Candidate:
    return Candidate(
        code=code,
        strength_score=score,
        dimensions={"trend": trend, "momentum": 60.0, "volume": 55.0, "volatility": 55.0},
        signal_action=action,
        atr_pct=atr,
        atr_p50=atr_p50,
        shares=100,
        stop_pct=3.0,
        take_profit_pct=6.0,
        risk_amount=1000.0,
    )


class TestCrossSection:
    def test_stronger_candidate_wins(self):
        ranked = rank_candidates(
            [candidate("000001", 60, 65), candidate("600519", 78, 90, action="strong_buy")],
            top_n=1,
        )
        assert ranked["600519"].selected is True
        assert ranked["000001"].selected is False
        assert ranked["600519"].rank_score > ranked["000001"].rank_score
        assert "排名第 2" in " ".join(ranked["000001"].reasons)

    def test_top_n_limits_selected_count(self):
        pool = [candidate(f"code{i}", 80 - i, 85 - i) for i in range(4)]
        for top_n in (1, 2, 3):
            ranked = rank_candidates(pool, top_n=top_n)
            assert sum(1 for item in ranked.values() if item.selected) == top_n

    def test_low_rank_score_rejected_even_if_top(self):
        ranked = rank_candidates([candidate("000001", 30, 20)], top_n=1)
        assert ranked["000001"].selected is False
        assert any("绝对下限" in reason for reason in ranked["000001"].reasons)

    def test_high_volatility_penalized_against_own_median(self):
        calm = score_candidate(candidate("A", 70, 75, atr=2.0, atr_p50=2.0))
        hot = score_candidate(candidate("B", 70, 75, atr=5.0, atr_p50=2.0))
        assert calm.rank_score > hot.rank_score
        assert hot.breakdown["vol_excess_penalty"] < 0

    def test_same_score_is_deterministic(self):
        pool = [candidate("B", 70, 70), candidate("A", 70, 70)]
        first = rank_candidates(pool, top_n=1)
        second = rank_candidates(list(reversed(pool)), top_n=1)
        assert [k for k, v in first.items() if v.selected] == [k for k, v in second.items() if v.selected]


def make_position(*, entry: float = 10.0, days: int = 6, highest: float = 10.0) -> Position:
    return Position(
        code="TEST", shares=1000, entry_price=entry, entry_date="2025-01-02",
        stop_price=round(entry * 0.95, 4), target_price=round(entry * 1.10, 4),
        risk_amount=500.0, initial_stop_pct=5.0,
        highest_price=highest, days_held=days,
    )


def baseline_and_thresholds(code: str = "TEST"):
    frame = make_frame(code, vol=0.5, n=100)
    baseline = estimate_baseline(frame, code)
    return baseline, per_symbol_thresholds(baseline)


class TestExitPolish:
    def test_hard_time_stop_kept_for_comparison(self):
        baseline, thresholds = baseline_and_thresholds()
        position = make_position(days=thresholds.max_hold_days + 1)
        decision = evaluate_exit(
            position=position, bar={"high": 10.6, "low": 10.2, "close": 10.5},
            baseline=baseline, thresholds=thresholds, exit_mode="hard",
            trend_reference=10.0,
        )
        assert decision.exit_at_next_open is True
        assert any("超过该股上限" in reason for reason in decision.reasons)

    def test_trend_extend_keeps_winner_above_ma10(self):
        baseline, thresholds = baseline_and_thresholds()
        position = make_position(days=thresholds.max_hold_days + 1, highest=10.8)
        decision = evaluate_exit(
            position=position, bar={"high": 10.9, "low": 10.4, "close": 10.6},
            baseline=baseline, thresholds=thresholds, exit_mode="trend_extend",
            trend_reference=10.0,
        )
        assert decision.exit_at_next_open is False
        assert decision.reasons == []

    def test_trend_break_exits_next_open(self):
        baseline, thresholds = baseline_and_thresholds()
        position = make_position(days=2, highest=10.5)
        decision = evaluate_exit(
            position=position, bar={"high": 10.1, "low": 9.7, "close": 9.8},
            baseline=baseline, thresholds=thresholds, exit_mode="trend_extend",
            trend_reference=10.0,
        )
        assert decision.exit_at_next_open is True
        assert any("跌破趋势线" in reason for reason in decision.reasons)

    def test_trailing_stop_moves_up_only_after_1r(self):
        baseline, thresholds = baseline_and_thresholds()
        position = make_position(days=2, highest=10.8)
        before = position.stop_price
        evaluate_exit(
            position=position, bar={"high": 10.9, "low": 10.3, "close": 10.7},
            baseline=baseline, thresholds=thresholds, exit_mode="trend_extend",
            trend_reference=10.0, trail_atr_mult=1.5,
        )
        assert position.stop_price > before
        assert position.stop_price < 10.8

    def test_r_multiple_uses_initial_risk_not_moved_stop(self):
        from src.quant_lab.portfolio_backtest import _trade_record

        position = make_position(entry=10.0, highest=12.0)
        position.stop_price = 11.5  # 追踪止损已高于入场价
        trade = _trade_record(position, "2025-01-10", 11.0, "测试", "intraday", 5)
        assert math.isfinite(trade["r_multiple"])
        assert trade["r_multiple"] == pytest.approx(2.0)  # (11-10)/(10*5%)

    def test_trailing_stop_effective_on_next_bar_not_same_bar(self):
        baseline, thresholds = baseline_and_thresholds()
        position = make_position(days=2, highest=10.8)
        first = evaluate_exit(
            position=position, bar={"high": 10.9, "low": 10.3, "close": 10.7},
            baseline=baseline, thresholds=thresholds, exit_mode="trend_extend",
            trend_reference=10.0,
        )
        assert first.exit_now is False
        second = evaluate_exit(
            position=position, bar={"high": 10.9, "low": 10.35, "close": 10.6},
            baseline=baseline, thresholds=thresholds, exit_mode="trend_extend",
            trend_reference=10.0,
        )
        assert second.exit_now is True
        assert second.price == position.stop_price
