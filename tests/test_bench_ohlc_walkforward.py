# -*- coding: utf-8 -*-
"""OHLC walk-forward 基准脚本的聚合与劣化对比纯函数测试（不跑真实数据）。"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import scripts.bench_ohlc_walkforward as benchmark
from scripts.bench_ohlc_walkforward import aggregate, compare_snapshots, main


def _rec(steps, mape, dir_pct):
    return {
        "steps": steps,
        "mape": dict(zip(("open", "high", "low", "close"), mape, strict=True)),
        "naive": dict(zip(("open", "high", "low", "close"), mape, strict=True)),
        "dir": dir_pct,
    }


def test_aggregate_weights_by_steps():
    records = {
        "A": _rec(100, (1.0, 2.0, 3.0, 4.0), 50.0),
        "B": _rec(300, (2.0, 4.0, 6.0, 8.0), 60.0),
    }
    agg = aggregate(records)
    assert agg["steps"] == 400
    assert agg["mape"]["open"] == 1.75
    assert agg["mape"]["close"] == 7.0
    assert agg["direction_hit_rate_pct"] == 57.5


def test_aggregate_empty_returns_zero_steps():
    agg = aggregate({})
    assert agg["steps"] == 0
    assert agg["mape"] == {}
    assert agg["direction_hit_rate_pct"] is None


def test_main_fails_when_data_directory_has_no_csv(tmp_path, capsys):
    exit_code = main(["--data-dir", str(tmp_path)])

    captured = capsys.readouterr()
    assert exit_code != 0
    assert "无有效 walk-forward 样本" in captured.err
    assert "AGG" not in captured.out


def test_main_fails_when_code_filter_matches_no_csv(tmp_path, capsys):
    data_dir = tmp_path / "bars"
    data_dir.mkdir()
    (data_dir / "600519.csv").write_text("date,open,high,low,close\\n", encoding="utf-8")

    exit_code = main(["--data-dir", str(data_dir), "--codes", "000001"])

    captured = capsys.readouterr()
    assert exit_code != 0
    assert "无有效 walk-forward 样本" in captured.err
    assert "AGG" not in captured.out


def test_main_keeps_success_for_nonempty_benchmark(monkeypatch, capsys):
    snapshot = {
        "aggregate": {
            "steps": 1,
            "mape": {"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0},
            "naive": {"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0},
            "direction_hit_rate_pct": 50.0,
        }
    }
    monkeypatch.setattr(benchmark, "run_benchmark", lambda **kwargs: snapshot)

    exit_code = benchmark.main([])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert 'AGG {"steps": 1' in captured.out
    assert "无有效 walk-forward 样本" not in captured.err


def test_compare_snapshots_detects_mape_and_direction_regression():
    baseline = {
        "aggregate": {
            "mape": {"open": 0.5, "high": 1.0, "low": 0.9, "close": 1.3},
            "direction_hit_rate_pct": 55.0,
        }
    }
    current = {
        "aggregate": {
            "mape": {"open": 0.6, "high": 1.0, "low": 0.9, "close": 1.3},
            "direction_hit_rate_pct": 51.0,
        }
    }
    problems = compare_snapshots(current, baseline)
    assert len(problems) == 2
    assert any("open MAPE" in p for p in problems)
    assert any("方向命中率" in p for p in problems)

    # 改进（MAPE 下降 / 命中上升）不报劣化
    better = {
        "aggregate": {
            "mape": {"open": 0.4, "high": 0.9, "low": 0.8, "close": 1.2},
            "direction_hit_rate_pct": 58.0,
        }
    }
    assert compare_snapshots(better, baseline) == []


def test_compare_snapshots_fails_closed_when_metrics_are_missing():
    baseline = {
        "aggregate": {
            "mape": {"open": 0.5, "high": 1.0, "low": 0.9, "close": 1.3},
            "direction_hit_rate_pct": 55.0,
        }
    }
    empty_current = {
        "aggregate": {
            "steps": 0,
            "mape": {},
            "direction_hit_rate_pct": None,
        }
    }

    problems = compare_snapshots(empty_current, baseline)

    assert len(problems) == 1
    assert problems[0].startswith("无法比较：缺少可用指标")
    assert "open MAPE" in problems[0]
    assert "方向命中率" in problems[0]
