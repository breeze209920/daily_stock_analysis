# -*- coding: utf-8 -*-
"""S3 A/B 对照服务测试：门槛先行、只对照不生效、默认关闭、一键回滚。"""
from __future__ import annotations

import json

from src.quant_lab.weight_gate import GateDecision
from src.services.shadow_ab_service import ENABLED_ENV, ShadowABService


def _shadow_record(*, changed=True, sources_real=True):
    raw = {
        "generated_at": "2026-12-17T00:00:00+00:00",
        "proposals": {
            "5d": {
                "dry_run": True,
                "weights_written": False,
                "score_sources": {"dimensions" if sources_real else "composite_proxy": 30},
                "proposal": {
                    "changed": changed,
                    "samples": 30,
                    "before": {"trend": 0.35, "momentum": 0.30, "volume": 0.20, "volatility": 0.15},
                    "after": {"trend": 0.40, "momentum": 0.25, "volume": 0.20, "volatility": 0.15},
                    "dimensions": {"trend": {"hit_rate_pct": 60.0}},
                },
            }
        },
    }
    return raw


def _write_ledger(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8",
    )


def _dimensions_provider():
    return [
        {"dimensions": {"trend": 80.0, "momentum": 60.0, "volume": 55.0, "volatility": 50.0}},
        {"dimensions": {"trend": 40.0, "momentum": 45.0, "volume": 50.0, "volatility": 52.0}},
    ]


def test_default_is_disabled(monkeypatch):
    monkeypatch.delenv(ENABLED_ENV, raising=False)
    assert ShadowABService.is_enabled() is False
    monkeypatch.setenv(ENABLED_ENV, "true")
    assert ShadowABService.is_enabled() is True


def test_gate_rejects_pure_proxy_so_no_ab_runs(tmp_path):
    shadow = tmp_path / "shadow.jsonl"
    _write_ledger(shadow, [_shadow_record(changed=True, sources_real=False)])
    svc = ShadowABService(
        shadow_ledger_path=shadow,
        ab_ledger_path=tmp_path / "ab.jsonl",
        dimensions_provider=_dimensions_provider,
    )
    report = svc.build_report()
    assert report["proposals_evaluated"] == 1
    assert report["proposals_rejected"] == 1
    assert report["proposals_admitted"] == 0
    assert report["admitted"] == []
    assert report["production_weights_untouched"] is True


def test_admitted_proposal_produces_comparison_only(tmp_path):
    shadow = tmp_path / "shadow.jsonl"
    _write_ledger(shadow, [_shadow_record(changed=True, sources_real=True)])
    svc = ShadowABService(
        shadow_ledger_path=shadow,
        ab_ledger_path=tmp_path / "ab.jsonl",
        dimensions_provider=_dimensions_provider,
        gate_config={"min_real_evidence_ratio": 1.0, "min_samples": 20, "min_edge_pp": 5.0, "max_delta": 0.15},
    )
    report = svc.build_report()
    assert report["proposals_admitted"] == 1
    entry = report["admitted"][0]
    assert entry["comparison"]["samples"] == 2
    assert entry["comparison"]["mean_delta"] is not None
    assert entry["production_weights_untouched"] is True
    assert report["weights_written"] is False


def test_ab_never_writes_production_weights(tmp_path, monkeypatch):
    weights_file = tmp_path / "strength_weights.json"
    weights_file.write_text("ORIGINAL", encoding="utf-8")
    monkeypatch.setenv("QUANT_LAB_STATE_DIR", str(tmp_path))
    shadow = tmp_path / "shadow.jsonl"
    _write_ledger(shadow, [_shadow_record(sources_real=True)])
    svc = ShadowABService(
        shadow_ledger_path=shadow,
        ab_ledger_path=tmp_path / "ab.jsonl",
        dimensions_provider=_dimensions_provider,
    )
    svc.run_once()
    assert weights_file.read_text(encoding="utf-8") == "ORIGINAL"  # 生产权重未被改


def test_ab_ledger_is_append_only(tmp_path):
    shadow = tmp_path / "shadow.jsonl"
    _write_ledger(shadow, [])
    svc = ShadowABService(
        shadow_ledger_path=shadow,
        ab_ledger_path=tmp_path / "ab.jsonl",
        dimensions_provider=_dimensions_provider,
    )
    svc.run_once()
    svc.run_once()
    lines = (tmp_path / "ab.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    assert all(json.loads(line)["dry_run"] is True for line in lines)


def test_one_click_rollback_is_disabling_switch_and_deleting_ledger(tmp_path):
    """一键回滚 = 关开关停调度 + 删独立 AB 账本；生产权重从未被写。"""
    shadow = tmp_path / "shadow.jsonl"
    _write_ledger(shadow, [_shadow_record(sources_real=True)])
    svc = ShadowABService(
        shadow_ledger_path=shadow,
        ab_ledger_path=tmp_path / "ab.jsonl",
        dimensions_provider=_dimensions_provider,
    )
    svc.run_once()
    ab = tmp_path / "ab.jsonl"
    assert ab.exists()
    # 回滚动作：删账本（模拟关开关由 is_enabled 测试覆盖）
    ab.unlink()
    assert not ab.exists()
    # 重新跑（persist=False）不会重建账本，生产权重仍 untouched
    report = svc.run_once(persist=False)
    assert report["production_weights_untouched"] is True
    assert not ab.exists()


def test_gate_evaluator_injection_controls_admission(tmp_path):
    shadow_record = _shadow_record(changed=False)  # 默认 gate 会拒
    shadow = tmp_path / "shadow.jsonl"
    _write_ledger(shadow, [shadow_record])

    def always_admit(payload):
        return GateDecision(admit=True, reasons=[])

    svc = ShadowABService(
        shadow_ledger_path=shadow,
        ab_ledger_path=tmp_path / "ab.jsonl",
        dimensions_provider=_dimensions_provider,
        gate_evaluator=always_admit,
    )
    report = svc.build_report()
    assert report["proposals_admitted"] == 1  # 注入的判定器生效


def test_missing_or_broken_shadow_ledger_degrades_to_empty(tmp_path):
    svc = ShadowABService(
        shadow_ledger_path=tmp_path / "nope.jsonl",
        ab_ledger_path=tmp_path / "ab.jsonl",
        dimensions_provider=_dimensions_provider,
    )
    assert svc.build_report()["proposals_evaluated"] == 0
    bad = tmp_path / "bad.jsonl"
    bad.write_text("not-json\n{bad\n", encoding="utf-8")
    svc2 = ShadowABService(
        shadow_ledger_path=bad,
        ab_ledger_path=tmp_path / "ab2.jsonl",
        dimensions_provider=_dimensions_provider,
    )
    assert svc2.build_report()["proposals_evaluated"] == 0
