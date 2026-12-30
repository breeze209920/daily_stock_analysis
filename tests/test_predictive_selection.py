# -*- coding: utf-8 -*-
"""预判性选股评分与稳健性评估测试。"""

from src.services.predictive_selection import evaluate_selection, patch_features, score_candidate


def _bars(count=40, start=100.0, step=0.3):
    bars = []
    for index in range(count):
        close = start + step * index
        prev = close - step if index else close
        bars.append({
            "date": f"2026-01-{index + 1:02d}",
            "open": prev,
            "high": max(prev, close) + 0.3,
            "low": min(prev, close) - 0.3,
            "close": close,
        })
    return bars


def _record(day, code, score, forward):
    return {
        "date": day,
        "code": code,
        "score": score,
        "forward_return_pct": forward,
    }


def test_patch_features_only_use_recent_window():
    bars = _bars(30)
    original = patch_features(bars, patches=(5,))["patches"]["5"]
    bars[0]["close"] = 1.0
    changed = patch_features(bars, patches=(5,))["patches"]["5"]
    assert original == changed


def test_score_is_directional_and_bounded():
    up = score_candidate(_bars(40, step=0.5), code="UP")
    down = score_candidate(_bars(40, step=-0.5), code="DOWN")
    assert 0 <= up["score"] <= 100
    assert 0 <= down["score"] <= 100
    assert up["score"] > 50 > down["score"]
    assert up["reason"] == "scored"


def test_insufficient_history_returns_neutral_score():
    result = score_candidate(_bars(2), code="SHORT")
    assert result["score"] == 50.0
    assert result["reason"] == "insufficient_history"


def test_gap_payload_exposes_quality_flags_and_prev_close_source():
    bars = _bars(40)
    bars[-1]["open"] = round(bars[-2]["close"] * 0.94, 4)
    result = score_candidate(bars, code="600519")
    gap = result["gap"]
    assert gap is not None
    assert isinstance(gap["quality_flags"], list)
    assert gap["prev_close_source"] in (
        "pre_close", "ref_prev_close", "prev_close", "prev_bar_close")
    assert "limit_open_up" not in gap["quality_flags"]
    assert "limit_open_down" not in gap["quality_flags"]


def test_evaluate_selection_reports_excess_and_splits():
    records = []
    for day_index in range(6):
        day = f"2026-02-{day_index + 1:02d}"
        records.extend([
            _record(day, "A", 90, 2.0),
            _record(day, "B", 80, -1.0),
            _record(day, "C", 70, -1.0),
            _record(day, "D", 60, -1.0),
        ])
    report = evaluate_selection(
        records,
        top_k=1,
        cost_pct=0.2,
        split_date="2026-02-04",
        min_valid_trades=2,
        min_valid_days=2,
        required_win_rate=50.0,
    )
    assert report["all"]["count"] == 6
    assert report["train"]["count"] == 3
    assert report["validation"]["count"] == 3
    assert report["all"]["excess_daily_mean"] > 0
    assert report["robust"] is True


def test_one_dominant_day_does_not_pass_robustness():
    records = [_record("2026-01-01", f"D{i}", 90, 8.0) for i in range(20)]
    for day_index in range(10):
        day = f"2026-03-{day_index + 1:02d}"
        records.append(_record(day, f"L{day_index}", 80, -0.5))
    report = evaluate_selection(
        records,
        top_k=20,
        cost_pct=0.2,
        split_date="2026-03-01",
        min_valid_trades=2,
        min_valid_days=2,
        sensitivity_drop_days=1,
        required_win_rate=50.0,
    )
    assert report["all"]["win_rate"] > 50.0
    assert report["sensitivity"]["win_rate"] < 50.0
    assert report["robust"] is False


def test_excess_positive_day_rate_catches_pseudo_alpha():
    """多数交易日跑输基准、仅少数极端日拉高均值的策略，提高门槛后必须被拒。"""
    records = []
    # 验证段 10 天：top 只在 1 天大涨，其余 9 天都略输给当日基准。
    for day_index in range(10):
        day = f"2026-04-{day_index + 1:02d}"
        if day_index == 0:
            records.extend([
                _record(day, "TOP", 99, 20.0),
                _record(day, "B1", 50, 0.0),
                _record(day, "B2", 40, 0.0),
            ])
        else:
            records.extend([
                _record(day, "TOP", 99, -1.0),
                _record(day, "B1", 50, 0.0),
                _record(day, "B2", 40, 0.0),
            ])
    loose = evaluate_selection(
        records, top_k=1, cost_pct=0.0, split_date="2026-04-01",
        min_valid_trades=2, min_valid_days=2, required_win_rate=0.0,
    )
    strict = evaluate_selection(
        records, top_k=1, cost_pct=0.0, split_date="2026-04-01",
        min_valid_trades=2, min_valid_days=2, required_win_rate=0.0,
        min_excess_day_rate=0.6,
    )
    valid = loose["validation"]
    assert valid["excess_daily_mean"] > 0  # 极端日把均值拉成正
    assert valid["excess_positive_day_rate"] <= 0.2  # 但只有 1/10 天真正跑赢
    assert loose["robust"] is True  # 旧口径（门槛 0）会放行
    assert strict["robust"] is False  # 新口径挡住伪 alpha
