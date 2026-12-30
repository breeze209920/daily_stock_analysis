# -*- coding: utf-8 -*-
"""下一交易日台账：缺口专项评估与 A/B 对照口径测试（P2-1）。"""
from __future__ import annotations

from src.services.kronos import next_day_ledger as ndl


def _row(**overrides):
    base = {
        "stock_code": "600519",
        "stock_name": "贵州茅台",
        "target_date": "2026-12-29",
        "anchor_close": 10.0,
        "pred_open": 10.1,
        "actual_open": 10.0,
        "anchor_source": "fresh",
        "model_raw_open": None,
    }
    base.update(overrides)
    return base


def test_gap_stats_buckets_and_ab_against_zero_gap_baseline():
    rows = [
        # 平开分档：预测 +1%，实际 0%，预测开盘误差 0.9901%，零缺口基线 0%
        _row(target_date="2026-12-26", pred_open=10.1, actual_open=10.0),
        # 大缺口分档：预测 +3%，实际 +5%，预测误差 1.9417%，基线 4.7619%
        _row(target_date="2026-12-27", pred_open=10.3, actual_open=10.5),
        # 小缺口分档：预测 -1%，实际 +1%，方向错，预测误差 1.9802%，基线 0.9901%
        _row(target_date="2026-12-28", pred_open=9.9, actual_open=10.1),
    ]
    gap = ndl._gap_stats(rows)

    assert gap["n"] == 3
    assert gap["target_days"] == 3
    assert gap["sufficient"] is False
    assert gap["min_target_days"] == 20
    assert gap["open_mape_pct"] == 1.628
    assert gap["baseline_open_mape_pct"] == 1.917
    assert gap["gap_err_pct_mean"] == 1.651
    assert gap["beat_zero_gap_baseline_pct"] == 33.33
    assert gap["gap_direction_n"] == 2
    assert gap["gap_direction_hit_rate_pct"] == 50.0
    assert gap["verdict"] == "样本目标日 3 < 20，仅作参考"

    buckets = {entry["key"]: entry for entry in gap["buckets"]}
    assert buckets["flat"]["n"] == 1
    assert buckets["small"]["n"] == 1
    assert buckets["medium"]["n"] == 0
    assert buckets["large"]["n"] == 1
    assert buckets["large"]["beat_zero_gap_baseline_pct"] == 100.0
    assert buckets["flat"]["gap_direction_n"] == 0
    assert buckets["small"]["gap_direction_hit_rate_pct"] == 0.0

    assert gap["variants"]["final"]["open_mape_pct"] == gap["open_mape_pct"]
    assert gap["variants"]["zero_gap_baseline"]["open_mape_pct"] == gap["baseline_open_mape_pct"]
    assert gap["variants"]["zero_gap_baseline"]["gap_err_pp_mean"] == 2.0
    assert gap["variants"]["raw_model"]["n"] == 0
    assert gap["variants"]["raw_model"]["open_mape_pct"] is None


def test_gap_stats_prefers_panel_baseline_and_compares_raw_model():
    rows = [
        # 面板基准 base_open 覆盖 pred_open
        _row(base_open=10.05, pred_open=10.5, actual_open=10.0, model_raw_open=10.2),
    ]
    gap = ndl._gap_stats(rows)

    assert gap["open_mape_pct"] == round(abs(10.05 - 10.0) / 10.0 * 100, 3)
    assert gap["gap_err_pct_mean"] == round(abs(10.05 - 10.0) / 10.05 * 100, 3)
    assert gap["variants"]["raw_model"]["n"] == 1
    assert gap["variants"]["raw_model"]["open_mape_pct"] == 2.0
    assert gap["variants"]["raw_model"]["calibration_beat_raw_pct"] == 100.0


def test_gap_stats_flags_limit_outlier_and_source_counts():
    rows = [
        _row(stock_code="600519", stock_name="贵州茅台", actual_open=11.0),   # 主板 +10% 涨停开盘
        _row(stock_code="600519", stock_name="贵州茅台", actual_open=9.0),    # 主板 -10% 跌停开盘
        _row(stock_code="300750", stock_name="宁德时代", actual_open=12.0),   # 创业板 +20% 涨停开盘
        _row(stock_code="600519", stock_name="贵州茅台", actual_open=15.0),   # |缺口| 50% 异常值
        _row(stock_code="600519", stock_name="贵州茅台", actual_open=10.2, anchor_source="stale"),
    ]
    gap = ndl._gap_stats(rows, excluded_quality=2)

    flags = gap["quality_flags"]
    assert flags["ex_rights"] == 2
    assert flags["limit_open_up"] == 2
    assert flags["limit_open_down"] == 1
    assert flags["gap_outlier"] == 1
    assert gap["prev_close_source"] == {"fresh": 4, "stale": 1}


def test_gap_stats_sufficient_gate_and_raw_calibration():
    rows = [
        _row(target_date=f"2026-12-{day:02d}", pred_open=10.05, actual_open=10.0, model_raw_open=10.2)
        for day in range(1, 21)
    ]
    gap = ndl._gap_stats(rows)

    assert gap["target_days"] == 20
    assert gap["sufficient"] is True
    assert gap["beat_zero_gap_baseline_pct"] == 0.0
    assert gap["verdict"] == "弱于零缺口基线（缺口预测可能引入噪声）"
    assert gap["variants"]["raw_model"]["calibration_beat_raw_pct"] == 100.0


def test_stats_exposes_gap_block_even_when_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "empty.db"))

    result = ndl.stats(days=7)

    assert result["verified"] == 0
    gap = result["gap"]
    assert gap["n"] == 0
    assert gap["sufficient"] is False
    assert gap["target_days"] == 0
    assert gap["verdict"] == "无可用缺口样本"
    assert len(gap["buckets"]) == 4
    assert gap["variants"]["raw_model"]["n"] == 0
