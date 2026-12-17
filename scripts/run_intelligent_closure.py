# -*- coding: utf-8 -*-
"""跑一轮端到端智能闭环（S2 影子学习 → S3 门槛/A-B → 决策链报告）。

前置：已执行 backfill_signal_dimensions.py 与 backfill_outcomes_full.py，
使决策信号带真实四维分、outcome 台账有真实前瞻结果。

红线：全程不写生产权重文件 ``strength_weights.json``；S2 只写影子账本、
S3 只写 A/B 账本、报告只读。脚本只在开头读一次生产权重指纹，结尾复核未变。

用法::

    python scripts/run_intelligent_closure.py
    python scripts/run_intelligent_closure.py --scan-limit 20000 --ab-samples 3000
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _weights_fingerprint() -> str:
    from src.quant_lab.strength import load_weights
    from src.quant_lab.weight_versions import weights_hash

    return weights_hash(load_weights())


def _dimension_samples(limit: int):
    """从已回填的四维分快照构造 A/B 对照样本（只读，不臆造）。"""
    from sqlalchemy import text

    from src.storage import DatabaseManager

    db = DatabaseManager.get_instance()
    samples = []
    with db._engine.begin() as connection:
        rows = connection.execute(
            text(
                "SELECT dimensions_json FROM decision_signals "
                "WHERE dimensions_json IS NOT NULL LIMIT :n"
            ),
            {"n": limit},
        ).fetchall()
    for row in rows:
        try:
            dims = json.loads(row.dimensions_json)
        except (TypeError, ValueError):
            continue
        if isinstance(dims, dict):
            samples.append({"dimensions": dims})
    return samples


def main() -> int:
    parser = argparse.ArgumentParser(description="跑一轮端到端智能闭环")
    parser.add_argument("--scan-limit", type=int, default=20000, help="S2 扫描 outcome 上限")
    parser.add_argument("--ab-samples", type=int, default=2000, help="A/B 对照维度样本数")
    args = parser.parse_args()

    before_hash = _weights_fingerprint()

    from src.services.decision_trace_service import DecisionTraceService
    from src.services.outcome_learning_service import OutcomeLearningService
    from src.services.shadow_ab_service import ShadowABService

    print("=== S2 影子学习 ===", flush=True)
    s2 = OutcomeLearningService()
    s2_report = s2.run_once(limit=args.scan_limit)
    assembly = s2_report.get("assembly") or {}
    print(
        "assembly: outcomes_seen=%s samples_built=%s skipped=%s"
        % (
            assembly.get("outcomes_seen"),
            assembly.get("samples_built"),
            assembly.get("skipped_no_return") or assembly.get("skipped"),
        ),
        flush=True,
    )
    for hz, payload in (s2_report.get("proposals") or {}).items():
        proposal = payload.get("proposal") or {}
        print(
            "  horizon=%s samples=%s sources=%s changed=%s"
            % (hz, payload.get("samples"), payload.get("score_sources"), proposal.get("changed")),
            flush=True,
        )
    print("shadow_ledger:", s2_report.get("ledger_path"), flush=True)

    print("=== S3 门槛 / A-B 对照 ===", flush=True)
    samples = _dimension_samples(args.ab_samples)
    print("ab dimension samples:", len(samples), flush=True)
    s3 = ShadowABService(dimensions_provider=lambda: samples)
    s3_report = s3.build_report()
    print(
        "evaluated=%s admitted=%s rejected=%s comparison_samples=%s"
        % (
            s3_report.get("proposals_evaluated"),
            s3_report.get("proposals_admitted"),
            s3_report.get("proposals_rejected"),
            s3_report.get("comparison_samples"),
        ),
        flush=True,
    )
    for item in s3_report.get("admitted") or []:
        metrics = (item.get("gate") or {}).get("metrics") or {}
        cmpn = item.get("comparison") or {}
        print(
            "  ADMITTED horizon=%s edge_pp=%s mean_delta=%s"
            % (item.get("horizon"), metrics.get("max_hit_edge_pp"), cmpn.get("mean_delta")),
            flush=True,
        )

    print("=== 决策链报告 ===", flush=True)
    trace = DecisionTraceService().build_report()
    print(
        "readonly=%s data_status=%s traces=%s"
        % (
            trace.get("readonly"),
            {k: v for k, v in (trace.get("data_status") or {}).items() if k != "note"},
            len(trace.get("traces") or []),
        ),
        flush=True,
    )

    after_hash = _weights_fingerprint()
    print("=== 生产权重核验 ===", flush=True)
    print("before_hash=%s after_hash=%s unchanged=%s" % (before_hash, after_hash, before_hash == after_hash), flush=True)

    summary = {
        "s2": {
            "outcomes_seen": assembly.get("outcomes_seen"),
            "samples_built": assembly.get("samples_built"),
            "proposals": {
                hz: {
                    "samples": p.get("samples"),
                    "score_sources": p.get("score_sources"),
                    "changed": (p.get("proposal") or {}).get("changed"),
                }
                for hz, p in (s2_report.get("proposals") or {}).items()
            },
        },
        "s3": {
            "evaluated": s3_report.get("proposals_evaluated"),
            "admitted": s3_report.get("proposals_admitted"),
            "rejected": s3_report.get("proposals_rejected"),
        },
        "trace": {"traces": len(trace.get("traces") or [])},
        "production_weights_unchanged": before_hash == after_hash,
    }
    print("CLOSURE_SUMMARY=" + json.dumps(summary, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
