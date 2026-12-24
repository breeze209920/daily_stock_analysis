"""API 基线压测回归判定单测：p95 劣化、新增悬挂、新增错误。"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from scripts.benchmark_api_baseline import compare_baselines

BASE = json.loads(
    (Path(__file__).resolve().parents[1] / "docs" / "architecture" / "api-baseline.json").read_text(encoding="utf-8")
)


def _mutate(mutator) -> dict:
    report = copy.deepcopy(BASE)
    path = next(iter(report["levels"][0]["endpoints"]))
    mutator(report["levels"][0]["endpoints"][path])
    return report


def test_self_compare_no_regression() -> None:
    assert compare_baselines(BASE, BASE) == []


def test_p95_regression_detected() -> None:
    report = _mutate(lambda m: m.update(p95_ms=m["p95_ms"] * 3 + 10))
    v = compare_baselines(report, BASE)
    assert any("p95" in x for x in v)


def test_new_hang_detected() -> None:
    report = _mutate(lambda m: m.update(hangs=m.get("hangs", 0) + 1))
    v = compare_baselines(report, BASE)
    assert any("悬挂" in x for x in v)


def test_new_error_detected() -> None:
    report = _mutate(lambda m: m.update(errors=m.get("errors", 0) + 1))
    v = compare_baselines(report, BASE)
    assert any("错误" in x for x in v)


def test_custom_p95_ratio() -> None:
    report = _mutate(lambda m: m.update(p95_ms=m["p95_ms"] * 1.3))
    assert compare_baselines(report, BASE, p95_ratio=1.5) == []
    assert any("p95" in x for x in compare_baselines(report, BASE, p95_ratio=1.2))
