# -*- coding: utf-8 -*-
"""缺口识别与 Gap-Lab 风格稳健性评估测试。"""

from src.services.ohlc_gap import (
    _normalize,
    _prev_atr_pct,
    _rolling_atr_pcts,
    _true_ranges,
    detect_gaps,
    evaluate_gap_rule,
    latest_gap,
)


def _bars(count=30, base=100.0, step=0.2):
    bars = []
    for index in range(count):
        close = base + step * index
        prev = close - step if index else close
        bars.append({
            "date": f"2026-01-{index + 1:02d}",
            "open": prev,
            "high": max(prev, close) + 0.4,
            "low": min(prev, close) - 0.4,
            "close": close,
        })
    return bars


def _gap_record(day, direction="down", close_return_pct=0.5):
    gap = 6.0 if direction == "down" else -6.0
    return {
        "date": day,
        "direction": direction,
        "kind": f"common_{direction}",
        "gap_pct": gap,
        "close_return_pct": close_return_pct,
    }


def test_detect_gaps_finds_down_breakout_and_fill():
    bars = _bars(12)
    bars[-1].update({
        "date": "2026-01-12",
        "open": 94.0,
        "high": 102.6,
        "low": 93.5,
        "close": 100.5,
    })
    records = detect_gaps(bars, min_gap_pct=1.0)
    assert records
    last = records[-1]
    assert last["direction"] == "down"
    assert last["kind"] == "breakout_down"
    assert last["filled_prev_close"] is True
    assert last["filled_prev_range"] is True
    assert abs(last["close_return_pct"] - (100.5 / 94.0 - 1) * 100) < 0.01


def test_detect_gaps_respects_min_gap_and_latest_gap():
    assert latest_gap(_bars(8), min_gap_pct=5.0) is None
    bars = _bars(8)
    bars[-1]["open"] = bars[-2]["close"] * 0.94
    bars[-1]["low"] = bars[-1]["open"] - 0.1
    gap = latest_gap(bars, min_gap_pct=3.0)
    assert gap is not None
    assert gap["direction"] == "down"


def test_rolling_atr_matches_naive_calculation():
    rows = _normalize(_bars(60))
    rolling = _rolling_atr_pcts(rows, _true_ranges(rows))
    for index in range(1, len(rows)):
        assert abs(rolling[index - 1] - _prev_atr_pct(rows, index)) < 1e-9


def test_gap_atr_uses_prior_bars_only():
    bars = _bars(20)
    last = bars[-1]
    last["open"] = bars[-2]["close"] * 0.95
    last["low"] = last["open"] - 0.2
    gap = latest_gap(bars, min_gap_pct=1.0)
    assert gap is not None
    assert gap["gap_atr"] > 0
    # 把最后一根的高低大幅拉开不应改变「缺口前」的 ATR 口径
    before = gap["gap_atr"]
    bars[-1]["high"] += 50
    assert latest_gap(bars, min_gap_pct=1.0)["gap_atr"] == before


def test_high_win_rate_dominated_by_one_day_is_not_robust():
    records = [_gap_record("2026-01-20", "down", 3.0) for _ in range(50)]
    for index in range(20):
        records.append(_gap_record(f"2026-02-{index + 1:02d}", "down", -0.1))
    report = evaluate_gap_rule(
        records,
        direction="down",
        min_gap_pct=5.0,
        max_gap_pct=7.0,
        split_date="2026-02-01",
    )
    assert report["all"]["win_rate"] >= 70.0
    assert report["robust"] is False
    assert report["sensitivity_drop_top_days"]["win_rate"] < 70.0


def test_balanced_rule_passes_time_and_sensitivity_checks():
    records = [
        _gap_record(f"2026-01-{index % 28 + 1:02d}", "down", 0.5)
        for index in range(60)
    ]
    records += [
        _gap_record(f"2026-03-{index % 10 + 1:02d}", "down", 0.5)
        for index in range(30)
    ]
    report = evaluate_gap_rule(
        records,
        direction="down",
        min_gap_pct=5.0,
        max_gap_pct=7.0,
        split_date="2026-03-01",
    )
    assert report["robust"] is True
    assert report["validation"]["count"] >= 15
    assert report["sensitivity_drop_top_days"]["win_rate"] >= 70.0
