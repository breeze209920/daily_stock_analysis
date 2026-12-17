# -*- coding: utf-8 -*-
"""全量回填 decision_signal_outcomes（S4 数据前置，闭环 S2/S3 的验证结果来源）。

按批调用唯一写入口 ``OutcomeBackfillService.apply(confirm=True, dry_run=False)``，
每批上限 500，循环直到无新增候选（evaluated=0）或达到 max_batches。

设计红线：
- **默认 dry-run**：不带 ``--confirm`` 只预览，不写库。
- **唯一写入口**：本脚本不直接 upsert，全部委托 outcome 服务（同引擎/同口径）。
- **可回滚**：回填只写 outcome 台账，不改决策信号、不改评分、不碰权重。

用法::

    python scripts/backfill_outcomes_full.py                    # 预览
    python scripts/backfill_outcomes_full.py --confirm          # 全量回填
    python scripts/backfill_outcomes_full.py --confirm --max-batches 2
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BATCH = 500


def main() -> int:
    parser = argparse.ArgumentParser(description="全量回填 outcome 台账")
    parser.add_argument("--confirm", action="store_true", help="实际写库；不带则仅预览")
    parser.add_argument("--max-batches", type=int, default=0, help="最多批次数，0=不限至收敛")
    args = parser.parse_args()

    from src.services.outcome_backfill_service import OutcomeBackfillService

    svc = OutcomeBackfillService()
    batches = []
    total_evaluated = 0
    total_created = 0
    total_updated = 0
    total_skipped = 0
    batch_no = 0

    while True:
        batch_no += 1
        if args.confirm:
            result = svc.apply(confirm=True, dry_run=False, limit=BATCH)
        else:
            result = svc.preview(limit=BATCH)
        evaluated = int(result.get("evaluated", result.get("evaluations_planned", 0)) or 0)
        created = int(result.get("created", 0) or 0)
        updated = int(result.get("updated", 0) or 0)
        skipped = int(result.get("skipped", 0) or 0)
        batches.append(
            {
                "batch": batch_no,
                "evaluated": evaluated,
                "created": created,
                "updated": updated,
                "skipped": skipped,
            }
        )
        total_evaluated += evaluated
        total_created += created
        total_updated += updated
        total_skipped += skipped
        print(
            "batch %s: evaluated=%s created=%s updated=%s skipped=%s"
            % (batch_no, evaluated, created, updated, skipped),
            flush=True,
        )
        if not args.confirm:
            break  # 预览只看首批规模
        # 收敛判定：evaluated=0，或本批无任何实际写入（retryable unable 会被反复
        # 枚举但结果不变，此时 created+updated=0，须停止以免无限空转）。
        if evaluated == 0:
            break
        if created + updated == 0:
            print("no new writes this batch; converged", flush=True)
            break
        if args.max_batches > 0 and batch_no >= args.max_batches:
            break

    report = {
        "dry_run": not args.confirm,
        "batches_run": batch_no,
        "total_evaluated": total_evaluated,
        "total_created": total_created,
        "total_updated": total_updated,
        "total_skipped": total_skipped,
        "write_entrypoint": "OutcomeBackfillService.apply(confirm=True, dry_run=False)",
    }
    print("SUMMARY=" + json.dumps(report, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
