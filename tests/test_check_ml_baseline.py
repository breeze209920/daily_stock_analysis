"""ML 准确率回归门禁单测：阈值判定与基线自比。"""

from __future__ import annotations

import json
from pathlib import Path

from scripts.check_ml_baseline import BASELINE, evaluate_regression

DATA = json.loads(BASELINE.read_text(encoding="utf-8"))
THRESHOLDS = DATA["thresholds"]


def _report(acc_delta_pp: float, brier_delta: float, coverage: float = 1.0) -> dict:
    return {
        "accuracy_delta_pp": acc_delta_pp,
        "brier_delta": brier_delta,
        "coverage": [1.0, coverage],
    }


def test_baseline_schema_and_metrics() -> None:
    assert DATA["schema_version"] == 1
    assert DATA["baseline_metrics"]["n"] == 688
    assert len(DATA["snapshot"]["files"]) == 8


def test_no_regression_passes() -> None:
    assert evaluate_regression(_report(0.0, 0.0), THRESHOLDS) == []
    assert evaluate_regression(_report(1.0, -0.01), THRESHOLDS) == []


def test_accuracy_drop_rejected() -> None:
    v = evaluate_regression(_report(-4.0, 0.0), THRESHOLDS)
    assert any("准确率下降" in x for x in v)


def test_brier_rise_rejected() -> None:
    v = evaluate_regression(_report(0.0, 0.03), THRESHOLDS)
    assert any("Brier 上升" in x for x in v)


def test_low_coverage_rejected() -> None:
    v = evaluate_regression(_report(0.0, 0.0, 0.5), THRESHOLDS)
    assert any("覆盖率" in x for x in v)


def test_bench_script_direct_invocation_has_sys_path() -> None:
    """bench_ml_prediction.py 直接运行时应能把仓库根加入 sys.path。"""
    text = (Path(__file__).resolve().parents[1] / "scripts" / "bench_ml_prediction.py").read_text(encoding="utf-8")
    assert "sys.path.insert(0, _ROOT)" in text
