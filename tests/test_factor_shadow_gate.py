# -*- coding: utf-8 -*-
"""因子影子权重证据充分度裁决门的单元测试。

覆盖：五级裁决分支 / 方向一致性 / 样本门槛 / 诚实降级 / 只读护栏 / 确定性 /
与 weight_gate 职责边界。全部离线、零 I/O、不碰生产权重。
"""
from __future__ import annotations

import inspect

import pytest

from src.quant_lab import factor_shadow_gate as g

CFG = {
    "min_records": 3,
    "min_samples": 300,
    "min_delta": 0.01,
    "min_consistency": 0.8,
}


def _rec(delta, samples=100, verdict="tie"):
    return {"comparison": {"validate": {
        "ic_delta": delta, "samples_valid": samples, "verdict": verdict,
    }}}


def _series(delta, n=4, samples=100, verdict="shadow_better"):
    return [_rec(delta, samples, verdict) for _ in range(n)]


# ---------------------------------------------------------------------------
# 五级裁决分支
# ---------------------------------------------------------------------------
def test_insufficient_when_records_or_samples_short():
    d = g.evaluate_evidence([_rec(0.05, 100)] * 2, CFG)  # 记录 2<3
    assert d.level == "insufficient"
    assert d.escalate_ready is False
    assert "enough_records" in d.checks and not d.checks["enough_records"]
    assert "继续积累" in d.next_action


def test_insufficient_when_samples_short_even_with_enough_records():
    d = g.evaluate_evidence([_rec(0.05, 50)] * 4, CFG)  # 样本 200<300
    assert d.level == "insufficient"
    assert not d.checks["enough_samples"]


def test_tie_when_all_deltas_below_min():
    d = g.evaluate_evidence([_rec(0.005, 100)] * 4, CFG)
    assert d.level == "tie"
    assert not d.checks["has_material_delta"]
    assert d.metrics["meaningful_records"] == 0


def test_tie_when_direction_wobbles():
    records = [_rec(0.03, 100), _rec(-0.03, 100), _rec(0.03, 100), _rec(-0.03, 100)]
    d = g.evaluate_evidence(records, CFG)
    assert d.level == "tie"
    assert not d.checks["consistent_direction"]
    assert d.metrics["consistency"] == pytest.approx(0.5, abs=1e-6)


def test_favor_production_when_consistent_negative():
    d = g.evaluate_evidence(_series(-0.04, n=4, verdict="production_better"), CFG)
    assert d.level == "favor_production"
    assert d.escalate_ready is False
    assert d.metrics["direction"] == "production"
    assert "维持生产权重" in d.next_action


def test_escalate_ready_when_consistent_positive():
    d = g.evaluate_evidence(_series(0.04, n=4), CFG)
    assert d.level == "escalate_ready"
    assert d.escalate_ready is True
    assert d.metrics["direction"] == "shadow"
    assert d.metrics["consistency"] == 1.0
    assert "人工复核" in d.next_action


# ---------------------------------------------------------------------------
# 门槛与指标细节
# ---------------------------------------------------------------------------
def test_config_override_lowers_threshold():
    # 放宽门槛后，同样 2 条记录即可升级
    d = g.evaluate_evidence(_series(0.04, n=2, samples=100), {
        "min_records": 2, "min_samples": 100, "min_delta": 0.01, "min_consistency": 0.8,
    })
    assert d.level == "escalate_ready"


def test_weighted_delta_by_samples():
    d = g.evaluate_evidence([_rec(0.02, 100), _rec(0.06, 300)], {
        "min_records": 2, "min_samples": 100, "min_delta": 0.01, "min_consistency": 0.8,
    })
    # (0.02*100 + 0.06*300)/400 = 0.05
    assert d.metrics["weighted_delta"] == pytest.approx(0.05, abs=1e-6)


def test_extract_accepts_raw_validate_shape():
    raw = {"ic_delta": 0.03, "samples_valid": 100, "verdict": "shadow_better"}
    d = g.evaluate_evidence([raw] * 4, CFG)
    assert d.metrics["records"] == 4


def test_malformed_records_are_skipped():
    dirty = [None, {}, {"comparison": {}}, {"comparison": {"validate": {}}}, _rec(0.03, 100)]
    d = g.evaluate_evidence(dirty, CFG)
    assert d.metrics["records"] == 1  # 只有 1 条有效
    assert d.level == "insufficient"


def test_deterministic():
    records = _series(0.04, n=4)
    assert g.evaluate_evidence(records, CFG).to_dict() == g.evaluate_evidence(records, CFG).to_dict()


# ---------------------------------------------------------------------------
# 只读护栏 + 职责边界
# ---------------------------------------------------------------------------
def test_readonly_guards_in_result():
    d = g.evaluate_evidence(_series(0.04, n=4), CFG)
    payload = d.to_dict()
    assert payload["weights_written"] is False
    assert payload["production_weights_untouched"] is True
    assert payload["readonly"] is True


def test_module_no_import_save_weights():
    """用 AST 精确检查 import 语句（避免 docstring 中的'不 import save_weights'文字误命中）。"""
    import ast
    tree = ast.parse(inspect.getsource(g))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    assert "save_weights" not in {name.rsplit(".", 1)[-1] for name in imported}


def test_distinct_from_weight_gate():
    """本门输入是证据历史、输出是充分度；不得复用 weight_gate 的 admit 语义。"""
    from src.quant_lab.weight_gate import evaluate_gate

    assert "evaluate_evidence" in g.__all__
    assert "admit" not in g.evaluate_evidence(_series(0.04, n=4), CFG).to_dict()
    # weight_gate 仍保留自己的 admit 语义，互不影响
    assert "admit" in evaluate_gate({"proposal": {}}).to_dict()
