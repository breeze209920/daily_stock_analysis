# -*- coding: utf-8 -*-
"""S3 门槛判定测试：影子提案 → admit/reject（默认保守、纯代理必拒）。"""
from __future__ import annotations

from src.quant_lab.feedback import MIN_DIRECTION_SAMPLES
from src.quant_lab.outcome_learning import (
    SOURCE_COMPOSITE_PROXY,
    SOURCE_DIMENSIONS,
)
from src.quant_lab.weight_gate import evaluate_gate


def _proposal(
    *,
    changed=True,
    samples=MIN_DIRECTION_SAMPLES + 5,
    sources=None,
    edge=8.0,
    delta=0.05,
    dry_run=True,
    written=False,
):
    before = {"trend": 0.35, "momentum": 0.30, "volume": 0.20, "volatility": 0.15}
    after = {
        "trend": before["trend"] + delta,
        "momentum": before["momentum"] - delta,
        "volume": before["volume"],
        "volatility": before["volatility"],
    }
    dims = {
        "trend": {"hit_rate_pct": 50.0 + edge},
        "momentum": {"hit_rate_pct": 50.0 - edge},
    }
    proposal = {
        "changed": changed,
        "samples": samples,
        "before": before,
        "after": after,
        "dimensions": dims,
        "reason": "test",
    }
    return {
        "dry_run": dry_run,
        "weights_written": written,
        "score_sources": sources or {SOURCE_DIMENSIONS: samples},
        "proposal": proposal,
    }


def test_real_evidence_proposal_is_admitted():
    decision = evaluate_gate(_proposal())
    assert decision.admit is True
    assert decision.reasons == []
    assert decision.checks["real_evidence_ratio"] is True
    assert decision.metrics["max_delta"] > 0


def test_pure_composite_proxy_is_rejected_by_default():
    payload = _proposal(sources={SOURCE_COMPOSITE_PROXY: MIN_DIRECTION_SAMPLES + 5})
    decision = evaluate_gate(payload)
    assert decision.admit is False
    assert decision.checks["real_evidence_ratio"] is False
    assert any("综合代理" in r for r in decision.reasons)


def test_mixed_evidence_below_ratio_is_rejected():
    total = 100
    payload = _proposal(
        sources={SOURCE_DIMENSIONS: 40, SOURCE_COMPOSITE_PROXY: 60},
        samples=total,
    )
    assert evaluate_gate(payload).admit is False  # 真实占比 40% < 门槛 99%


def test_default_ratio_admits_real_production_shape_and_rejects_98pct():
    """治理决策固化：默认 0.99 门槛精准容忍实测 99.67%，98% 仍被拒。"""
    # 生产实测形态：6681 真实 + 22 代理 = 99.67%
    production_shape = evaluate_gate(
        _proposal(sources={SOURCE_DIMENSIONS: 6681, SOURCE_COMPOSITE_PROXY: 22}, samples=6703)
    )
    assert production_shape.admit is True
    assert production_shape.checks["real_evidence_ratio"] is True
    # 低于门槛仍需拒绝：98% < 99%
    below = evaluate_gate(
        _proposal(sources={SOURCE_DIMENSIONS: 98, SOURCE_COMPOSITE_PROXY: 2}, samples=100)
    )
    assert below.admit is False
    assert below.checks["real_evidence_ratio"] is False
    assert any("99%" in r or "0.99" in r for r in below.reasons)


def test_gate_rejects_each_failed_check():
    assert evaluate_gate(_proposal(changed=False)).checks["changed"] is False
    assert evaluate_gate(_proposal(samples=3)).checks["min_samples"] is False
    assert evaluate_gate(_proposal(edge=1.0)).checks["significant_edge"] is False
    assert evaluate_gate(_proposal(delta=0.5)).checks["bounded_delta"] is False
    assert evaluate_gate(_proposal(written=True)).checks["dry_run_only"] is False


def test_gate_rejects_invalid_payload_and_out_of_range_weights():
    assert evaluate_gate({}).admit is False
    payload = _proposal()
    payload["proposal"]["after"]["trend"] = 0.99  # 越界
    decision = evaluate_gate(payload)
    assert decision.checks["valid_weights"] is False
    assert decision.admit is False


def test_gate_config_can_relax_ratio_for_explicit_gray():
    payload = _proposal(sources={SOURCE_DIMENSIONS: 60, SOURCE_COMPOSITE_PROXY: 40})
    strict = evaluate_gate(payload)
    relaxed = evaluate_gate(payload, {"min_real_evidence_ratio": 0.5})
    assert strict.admit is False
    assert relaxed.checks["real_evidence_ratio"] is True


def test_gate_decision_to_dict_is_auditable():
    d = evaluate_gate(_proposal()).to_dict()
    assert {"admit", "checks", "reasons", "config", "metrics"} <= set(d)
    assert isinstance(d["checks"], dict) and isinstance(d["reasons"], list)
