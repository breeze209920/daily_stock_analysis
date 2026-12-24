"""事件循环基准棘轮判定单测：放行正常波动、拦截显著劣化。"""

from __future__ import annotations

import json
from pathlib import Path

from scripts.check_event_loop_bench import evaluate_ratchet

REPO_ROOT = Path(__file__).resolve().parents[1]
BASELINE = json.loads(
    (REPO_ROOT / "docs" / "architecture" / "perf-baseline.json").read_text(encoding="utf-8")
)


def _row(gap_ms: float, probes: int) -> dict:
    return {"probe_gap_max_ms": gap_ms, "probes_during_slow": probes}


def test_baseline_accepts_normal_fluctuation() -> None:
    """参考基线附近与 3× 容忍内的波动应放行。"""
    assert evaluate_ratchet(_row(35.5, 11), BASELINE) == []
    assert evaluate_ratchet(_row(60.0, 10), BASELINE) == []


def test_baseline_rejects_regression_in_probe_gap() -> None:
    """卡顿超过 基线×3 或硬阈值应拦截。"""
    failed = evaluate_ratchet(_row(120.0, 11), BASELINE)
    assert any("probe_gap_max_ms" in f for f in failed)


def test_baseline_rejects_drop_in_probes() -> None:
    """健康探测次数跌破 基线-容忍 下限应拦截。"""
    failed = evaluate_ratchet(_row(35.5, 5), BASELINE)
    assert any("probes_during_slow" in f for f in failed)


def test_baseline_schema_is_valid() -> None:
    assert BASELINE["schema_version"] == 1
    assert BASELINE["metric"] == "event_loop_blocking"
    assert BASELINE["ratchet"]["probe_gap_max_ms_hard"] == 150.0
