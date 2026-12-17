# -*- coding: utf-8 -*-
"""S4 数据前置 + 自进化治理的端到端单测（纯隔离，不碰生产库/权重）。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from src.quant_lab.outcome_learning import (
    SOURCE_RESOLVER,
    dimension_scores_for,
    signal_dimensions_resolver,
)
from src.quant_lab.weight_versions import WeightVersionLedger, weights_hash
from src.services.decision_signal_service import DecisionSignalService
from src.services.decision_trace_service import DecisionTraceService

DIMS = {"trend": 70.0, "momentum": 62.0, "volume": 55.0, "volatility": 48.0}


# ---------- 四维分快照规范化 ----------

def test_dimensions_snapshot_accepts_full_direct_dict():
    raw = DecisionSignalService._normalize_dimensions_snapshot(dict(DIMS))
    assert raw is not None
    assert json.loads(raw) == DIMS


def test_dimensions_snapshot_accepts_predictor_strength_shape():
    payload = {"available": True, "dimensions": DIMS, "inputs": {"rsi14": 55}}
    assert json.loads(DecisionSignalService._normalize_dimensions_snapshot(payload)) == DIMS


def test_dimensions_snapshot_rejects_incomplete_invalid_and_unavailable():
    assert DecisionSignalService._normalize_dimensions_snapshot({"trend": 70, "momentum": 60}) is None
    assert DecisionSignalService._normalize_dimensions_snapshot({**DIMS, "trend": "bad"}) is None
    assert DecisionSignalService._normalize_dimensions_snapshot({**DIMS, "volume": 150}) is None
    assert DecisionSignalService._normalize_dimensions_snapshot({"available": False, "dimensions": DIMS}) is None
    assert DecisionSignalService._normalize_dimensions_snapshot(None) is None
    assert DecisionSignalService._normalize_dimensions_snapshot("{broken") is None


def test_signal_dimensions_resolver_reads_json_and_dict():
    signal_json = SimpleNamespace(dimensions_json=json.dumps(DIMS))
    signal_dict = SimpleNamespace(dimensions=DIMS)
    assert signal_dimensions_resolver(None, signal_json) == DIMS
    assert signal_dimensions_resolver(None, signal_dict) == DIMS
    assert signal_dimensions_resolver(None, SimpleNamespace()) is None
    assert signal_dimensions_resolver(None, SimpleNamespace(dimensions_json="{bad")) is None


def test_dimension_scores_for_prefers_resolver_over_proxy():
    signal = SimpleNamespace(dimensions_json=json.dumps(DIMS), score=50)
    scores, source = dimension_scores_for(SimpleNamespace(stock_return_pct=2.0), signal, signal_dimensions_resolver)
    assert scores == DIMS and source == SOURCE_RESOLVER


# ---------- outcome 回填安全门控 ----------

def test_backfill_default_is_dry_run_and_never_calls_run_outcomes():
    from src.services.outcome_backfill_service import OutcomeBackfillService

    class FakeOutcome:
        def run_outcomes(self, **kwargs):
            raise AssertionError("默认 dry-run 不应调用写入口")

        def _optional_positive_int(self, value, name):
            return None

        def _normalize_optional_enum(self, value, allowed, name):
            return None

        def _normalize_horizons(self, values):
            return values

        def _list_actionable_candidate_signals(self, **kwargs):
            return [SimpleNamespace(id=1, stock_code="600001", horizon="5d")]

        def _horizons_for_signal(self, signal, requested):
            return ["5d"]

    svc = OutcomeBackfillService(FakeOutcome())
    report = svc.apply()  # 无任何确认参数
    assert report["dry_run"] is True and report["writes_performed"] is False
    assert report["confirmed"] is False
    assert report["evaluations_planned"] == 1

    report2 = svc.apply(confirm=True, dry_run=True)  # 只 confirm 不够
    assert report2["writes_performed"] is False


def test_backfill_writes_only_on_double_explicit_confirm():
    from src.services.outcome_backfill_service import OutcomeBackfillService

    calls = []

    class FakeOutcome:
        def run_outcomes(self, **kwargs):
            calls.append(kwargs)
            return {"evaluated": 2, "created": 2}

    svc = OutcomeBackfillService(FakeOutcome())
    result = svc.apply(confirm=True, dry_run=False, limit=7)
    assert result["writes_performed"] is True and result["dry_run"] is False
    assert calls and calls[0]["limit"] == 7


# ---------- 权重版本账本 ----------

def test_version_ledger_register_list_compare_and_rollback(tmp_path):
    ledger = WeightVersionLedger(tmp_path / "versions.jsonl")
    v1 = ledger.register({"trend": 0.4, "momentum": 0.3, "volume": 0.2, "volatility": 0.1}, {"source": "shadow"})
    v2 = ledger.register(
        {"trend": 0.3, "momentum": 0.3, "volume": 0.25, "volatility": 0.15},
        {"source": "ab"},
        kind="ab",
    )
    assert v1["version_id"] != v2["version_id"]
    assert v1["production_weights_untouched"] is True
    versions = ledger.list_versions()
    assert [v["version_id"] for v in versions] == [v2["version_id"], v1["version_id"]]
    assert ledger.get_version(v1["version_id"])["weights_hash"] == v1["weights_hash"]

    diff = ledger.compare(v1["version_id"], v2["version_id"])
    assert diff is not None and diff["deltas"]["trend"] < 0

    plan = ledger.rollback_plan(v1["version_id"])
    assert plan["requires_explicit_apply"] is True
    assert plan["target_version_id"] == v1["version_id"]
    assert plan["production_weights_untouched"] is True
    assert ledger.rollback_plan("missing") is None


def test_version_ledger_corrupt_lines_skipped(tmp_path):
    path = tmp_path / "versions.jsonl"
    path.write_text("{bad line\n" + json.dumps({"version_id": "ok", "weights_hash": "h"}) + "\n", encoding="utf-8")
    ledger = WeightVersionLedger(path)
    assert [v["version_id"] for v in ledger.list_versions()] == ["ok"]


def test_weights_hash_stable_across_order():
    assert weights_hash({"trend": 0.4, "momentum": 0.3, "volume": 0.2, "volatility": 0.1}) == weights_hash(
        {"volatility": 0.1, "volume": 0.2, "momentum": 0.3, "trend": 0.4}
    )


# ---------- 可解释报告 ----------

def _write_jsonl(path, rows):
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")


def test_trace_report_with_empty_ledgers_is_honest(tmp_path):
    svc = DecisionTraceService(
        shadow_ledger_path=tmp_path / "none_shadow.jsonl",
        ab_ledger_path=tmp_path / "none_ab.jsonl",
        versions_ledger_path=tmp_path / "none_v.jsonl",
        production_weights=DIMS,
    )
    report = svc.build_report()
    assert report["readonly"] is True and report["production_weights_untouched"] is True
    assert report["data_status"] == {
        "shadow_records": 0,
        "ab_runs": 0,
        "versions": 0,
        "note": report["data_status"]["note"],
    }
    assert "数据积累缺口" in report["data_status"]["note"]
    assert report["production_weights"]["matches_version_id"] is None
    assert report["traces"] == []


def test_trace_report_links_shadow_gate_ab_and_version(tmp_path):
    shadow_path = tmp_path / "shadow.jsonl"
    ab_path = tmp_path / "ab.jsonl"
    versions_path = tmp_path / "versions.jsonl"
    after = {"trend": 0.35, "momentum": 0.3, "volume": 0.2, "volatility": 0.15}
    proposal = {
        "generated_at": "2026-12-17T10:00:00+00:00",
        "assembly": {"outcomes_seen": 30, "samples_built": 30},
        "proposals": {
            "5d": {
                "score_sources": {"resolver": 30},
                "proposal": {"changed": True, "after": after, "reason": "evidence ok"},
            }
        },
    }
    _write_jsonl(shadow_path, [proposal])
    _write_jsonl(
        ab_path,
        [
            {
                "source_generated_at": "2026-12-17T10:00:00+00:00",
                "admitted": [
                    {
                        "horizon": "5d",
                        "gate": {"admit": True, "checks": {"sample_size": True}, "reasons": []},
                        "comparison": {"mean_abs_diff": 0.01},
                    }
                ],
            }
        ],
    )
    ledger = WeightVersionLedger(versions_path)
    version = ledger.register(after, {"source": "ab", "proposal_at": "2026-12-17T10:00:00+00:00"}, kind="ab")

    svc = DecisionTraceService(
        shadow_ledger_path=shadow_path,
        ab_ledger_path=ab_path,
        versions_ledger_path=versions_path,
        production_weights={"trend": 0.4, "momentum": 0.3, "volume": 0.2, "volatility": 0.1},
    )
    report = svc.build_report()
    assert len(report["traces"]) == 1
    trace = report["traces"][0]
    assert trace["why_proposed"]["has_real_dimensional_evidence"] is True
    assert trace["why_proposed"]["changed"] is True
    assert trace["gate_and_ab"]["admitted"] is True
    assert trace["gate_and_ab"]["comparison"] == {"mean_abs_diff": 0.01}
    assert trace["version"]["registered"] is True
    assert trace["version"]["version_id"] == version["version_id"]
    assert report["production_weights"]["matches_version_id"] is None


def test_trace_report_proxy_only_marked_weak(tmp_path):
    shadow_path = tmp_path / "shadow.jsonl"
    _write_jsonl(
        shadow_path,
        [
            {
                "generated_at": "t0",
                "proposals": {
                    "5d": {
                        "score_sources": {"composite_proxy": 30},
                        "proposal": {"changed": False, "after": {"trend": 0.25, "momentum": 0.25, "volume": 0.25, "volatility": 0.25}},
                    }
                },
            }
        ],
    )
    svc = DecisionTraceService(
        shadow_ledger_path=shadow_path,
        ab_ledger_path=tmp_path / "ab.jsonl",
        versions_ledger_path=tmp_path / "v.jsonl",
        production_weights=DIMS,
    )
    trace = svc.build_report()["traces"][0]
    assert trace["why_proposed"]["has_real_dimensional_evidence"] is False
    assert "仅综合分代理" in trace["why_proposed"]["explanation"]
    assert trace["gate_and_ab"]["admitted"] is False
    assert trace["version"]["registered"] is False


def test_trace_report_corrupt_shadow_lines_skipped(tmp_path):
    path = tmp_path / "shadow.jsonl"
    path.write_text("{bad\n", encoding="utf-8")
    svc = DecisionTraceService(
        shadow_ledger_path=path,
        ab_ledger_path=tmp_path / "ab.jsonl",
        versions_ledger_path=tmp_path / "v.jsonl",
        production_weights=DIMS,
    )
    assert svc.build_report()["data_status"]["shadow_records"] == 0


if __name__ == "__main__":
    pytest.main([__file__])


def test_dimensions_persisted_and_read_back_on_isolated_db(tmp_path, monkeypatch):
    """端到端：完整四维分透传落库 → 序列化读回 → resolver 作为真实证据。"""

    from src.config import Config
    from src.repositories.decision_signal_repo import DecisionSignalRepository
    from src.services.decision_signal_service import DecisionSignalService
    from src.storage import DatabaseManager, DecisionSignalRecord

    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "s4_signals.db"))
    Config.reset_instance()
    DatabaseManager.reset_instance()
    isolated_db = DatabaseManager.get_instance()
    try:
        service = DecisionSignalService(repo=DecisionSignalRepository(isolated_db))
        result = service.create_signal(
            {
                "stock_code": "SH600519",
                "market": "cn",
                "source_type": "analysis",
                "trigger_source": "api",
                "action": "buy",
                "score": 83,
                "horizon": "5d",
                "dimensions": dict(DIMS),
            }
        )
        item = result["item"]
        assert item["dimensions"] == DIMS

        # 无 dimensions 的信号保持 NULL（向后兼容）
        item2 = service.create_signal(
            {
                "stock_code": "SZ000001",
                "market": "cn",
                "source_type": "analysis",
                "trigger_source": "api",
                "action": "buy",
                "score": 60,
                "horizon": "3d",
            }
        )["item"]
        assert item2["dimensions"] is None

        # resolver 从真实 ORM 行读回 → S2 判定为真实分维度证据
        with isolated_db.get_session() as session:
            row = session.query(DecisionSignalRecord).filter_by(stock_code="600519").first()
            scores, source = dimension_scores_for(
                SimpleNamespace(stock_return_pct=2.0), row, signal_dimensions_resolver
            )
            assert scores == DIMS and source == SOURCE_RESOLVER
    finally:
        DatabaseManager.reset_instance()
        Config.reset_instance()


def test_rejected_proposal_gate_reason_is_traceable(tmp_path):
    """真实闭环发现的回归：被 gate 拒绝的提案须在 A/B 账本+决策链里留下拒绝原因。"""
    from src.services.shadow_ab_service import ShadowABService

    payload = {
        "dry_run": True,
        "weights_written": False,
        # 纯代理证据（真实占比 0%）：任何门槛下都必拒，稳定测"被拒原因可追溯"。
        # 注：全量闭环曾以 99.67% 被拒，但 0.99 治理决策后该形态转为准入（见 test_weight_gate）。
        "score_sources": {"composite_proxy": 6703},
        "proposal": {
            "changed": True,
            "samples": 6703,
            "before": {"trend": 0.35, "momentum": 0.3, "volume": 0.2, "volatility": 0.15},
            "after": {"trend": 0.352172, "momentum": 0.301927, "volume": 0.197263, "volatility": 0.148637},
            "dimensions": {"trend": {"hit_rate_pct": 56.88}},
        },
    }
    shadow_path = tmp_path / "shadow.jsonl"
    _write_jsonl(shadow_path, [{"generated_at": "t-reject", "proposals": {"3d": payload}}])
    ab_path = tmp_path / "ab.jsonl"

    s3 = ShadowABService(shadow_ledger_path=shadow_path, ab_ledger_path=ab_path)
    report = s3.build_report()
    assert report["proposals_admitted"] == 0 and report["proposals_rejected"] == 1
    assert len(report["rejected_details"]) == 1
    reasons = report["rejected_details"][0]["gate"]["reasons"]
    assert any("真实分维度证据占比" in r for r in reasons)

    # 落账本后，决策链报告应读取到真实 gate 拒绝原因（而非笼统"门槛未过"）
    s3.append_ledger(report)
    trace_svc = DecisionTraceService(
        shadow_ledger_path=shadow_path,
        ab_ledger_path=ab_path,
        versions_ledger_path=tmp_path / "v.jsonl",
        production_weights=DIMS,
    )
    trace = trace_svc.build_report()["traces"][0]
    assert trace["gate_and_ab"]["admitted"] is False
    assert trace["gate_and_ab"]["gate"] is not None
    assert "真实分维度证据占比" in trace["gate_and_ab"]["explanation"]


# ---------- 闭环脚本版本登记（准入才登记、幂等、不碰生产权重） ----------

def test_closure_version_register_only_admitted_and_idempotent(tmp_path):
    """治理决策后的闭环：准入提案登记版本、重复运行幂等、被拒与坏账本不登记。"""
    from scripts.run_intelligent_closure import register_admitted_versions

    weights = {"trend": 0.352172, "momentum": 0.301927, "volume": 0.197263, "volatility": 0.148637}
    report = {
        "admitted": [
            {
                "source_generated_at": "2026-12-17T12:22:18+00:00",
                "horizon": "3d",
                "shadow_weights": weights,
                "gate": {"checks": {"real_evidence_ratio": True}, "metrics": {"samples": 6703}},
                "comparison": {"samples": 3000, "mean_delta": 0.4},
            }
        ],
        "rejected_details": [{"source_generated_at": "t", "gate": {"admit": False}}],
    }
    ledger = WeightVersionLedger(tmp_path / "versions.jsonl")

    first = register_admitted_versions(report, ledger=ledger)
    assert len(first) == 1
    row = ledger.list_versions(limit=10)[0]
    assert row["weights_hash"] == weights_hash(weights)
    assert row["production_weights_untouched"] is True
    assert row["provenance"]["horizon"] == "3d"
    assert row["provenance"]["ab_comparison"]["samples"] == 3000

    # 幂等：同 generated_at + horizon + hash 不重复登记
    second = register_admitted_versions(report, ledger=ledger)
    assert second == []
    assert len(ledger.list_versions(limit=10)) == 1

    # 被拒 / 坏账本：不登记
    assert register_admitted_versions({"admitted": [], "rejected_details": [{"gate": {}}]}, ledger=ledger) == []
    assert register_admitted_versions(
        {"admitted": [{"shadow_weights": "bad", "source_generated_at": "t", "horizon": "1d"}]}, ledger=ledger
    ) == []
    assert len(ledger.list_versions(limit=10)) == 1


def test_ab_run_once_persists_admission_for_decision_trace(tmp_path):
    """回归：A/B 必须落盘本轮判定，决策链才能显示准入（避免已登记版本却显示无判定）。"""
    from src.services.shadow_ab_service import ShadowABService

    accepted = {
        "dry_run": True,
        "weights_written": False,
        "score_sources": {"resolver": 6681, "composite_proxy": 22},  # 99.67% >= 0.99
        "proposal": {
            "changed": True,
            "samples": 6703,
            "before": {"trend": 0.35, "momentum": 0.3, "volume": 0.2, "volatility": 0.15},
            "after": {"trend": 0.352172, "momentum": 0.301927, "volume": 0.197263, "volatility": 0.148637},
            "dimensions": {"trend": {"hit_rate_pct": 56.88}},
        },
    }
    shadow_path = tmp_path / "shadow.jsonl"
    ab_path = tmp_path / "ab.jsonl"
    _write_jsonl(shadow_path, [{"generated_at": "t-admit", "proposals": {"3d": accepted}}])

    svc = ShadowABService(
        shadow_ledger_path=shadow_path,
        ab_ledger_path=ab_path,
        dimensions_provider=lambda: [{"dimensions": dict(DIMS)}],
    )
    report = svc.run_once(persist=True)
    assert report["proposals_admitted"] == 1
    assert ab_path.exists() and len(ab_path.read_text(encoding="utf-8").strip().splitlines()) == 1

    trace = DecisionTraceService(
        shadow_ledger_path=shadow_path,
        ab_ledger_path=ab_path,
        versions_ledger_path=tmp_path / "v.jsonl",
        production_weights=DIMS,
    ).build_report()["traces"][0]
    assert trace["gate_and_ab"]["admitted"] is True
    assert trace["gate_and_ab"]["gate"]["admit"] is True
