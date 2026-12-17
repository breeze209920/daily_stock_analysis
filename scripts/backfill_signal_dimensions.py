# -*- coding: utf-8 -*-
"""为存量决策信号回填真实四维强度分快照（S4 数据前置，闭环 S2/S3 的证据来源）。

用途：``decision_signals`` 有上万条但历史信号的 ``dimensions_json`` 为 NULL，
导致 S2 影子学习只能走综合分弱代理、S3 门槛永远拒绝。本脚本从 ``stock_daily``
取锚定日（含）往前 40 根日线，用 :func:`dimension_scores` 算出真实四维分，
回填到 ``dimensions_json``（只填 NULL，幂等；不改动任何已有值）。

设计红线：
- **默认 dry-run**：不带 ``--confirm`` 只预览可回填条数与样本，不写库。
- **只填空**：``WHERE dimensions_json IS NULL``，绝不覆盖上游已写入的快照。
- **不改评分/不碰权重**：只更新信号行的 dimensions_json 一个字段。

用法::

    python scripts/backfill_signal_dimensions.py                 # 预览
    python scripts/backfill_signal_dimensions.py --limit 500 --confirm
    python scripts/backfill_signal_dimensions.py --confirm        # 全量
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BATCH = 300
LOOKBACK_BARS = 40
MIN_BARS = 30


def _anchor_date(svc, signal):
    return svc._anchor_date(signal)


def _compute_dimensions(db, repo, code, anchor_date):
    import pandas as pd
    from sqlalchemy import text

    with db._engine.begin() as connection:
        rows = connection.execute(
            text(
                "SELECT close, high, low, volume FROM stock_daily "
                "WHERE code=:c AND date<=:d ORDER BY date DESC LIMIT :n"
            ),
            {"c": code, "d": str(anchor_date), "n": LOOKBACK_BARS},
        ).fetchall()
    if len(rows) < MIN_BARS:
        return None
    frame = pd.DataFrame(
        [
            {
                "close": float(r.close),
                "high": float(r.high),
                "low": float(r.low),
                "volume": float(r.volume or 0.0),
            }
            for r in rows
        ]
    )
    from src.quant_lab.strength import dimension_scores
    from src.services.decision_signal_service import DecisionSignalService

    result = dimension_scores(frame)
    if not result.get("available"):
        return None
    return DecisionSignalService._normalize_dimensions_snapshot(result.get("dimensions"))


def main() -> int:
    parser = argparse.ArgumentParser(description="回填决策信号四维分快照")
    parser.add_argument("--limit", type=int, default=0, help="最多处理条数，0=不限")
    parser.add_argument("--confirm", action="store_true", help="实际写库；不带则仅预览")
    args = parser.parse_args()

    from sqlalchemy import select

    from src.config import Config
    from src.repositories.stock_repo import StockRepository
    from src.services.decision_signal_outcome_service import DecisionSignalOutcomeService
    from src.storage import DatabaseManager, DecisionSignalRecord

    Config.reset_instance()
    DatabaseManager.reset_instance()
    db = DatabaseManager.get_instance()
    repo = StockRepository(db)
    svc = DecisionSignalOutcomeService()

    processed = 0
    computable = 0
    written = 0
    no_anchor = 0
    too_few = 0
    samples = []
    global_limit = args.limit if args.limit > 0 else None

    while True:
        with db.get_session() as session:
            query = (
                select(DecisionSignalRecord)
                .where(DecisionSignalRecord.dimensions_json.is_(None))
                .order_by(DecisionSignalRecord.id.asc())
                .limit(BATCH)
            )
            batch = session.scalars(query).all()
            if not batch:
                break
            snapshot = [(row.id, row.stock_code, dict(row.__dict__)) for row in batch]

        from types import SimpleNamespace

        for signal_id, code, row_dict in snapshot:
            if global_limit is not None and processed >= global_limit:
                break
            processed += 1
            signal = SimpleNamespace(**row_dict)
            anchor = _anchor_date(svc, signal)
            if anchor is None:
                no_anchor += 1
                continue
            dims_json = _compute_dimensions(db, repo, code, anchor)
            if dims_json is None:
                too_few += 1
                continue
            computable += 1
            if len(samples) < 5:
                samples.append({"signal_id": signal_id, "code": code, "dimensions": json.loads(dims_json)})
            if args.confirm:
                with db.get_session() as session:
                    row = session.get(DecisionSignalRecord, signal_id)
                    if row is not None and row.dimensions_json is None:
                        row.dimensions_json = dims_json
                        session.commit()
                        written += 1
        if global_limit is not None and processed >= global_limit:
            break
        if len(snapshot) < BATCH:
            break

    report = {
        "dry_run": not args.confirm,
        "processed": processed,
        "computable": computable,
        "written": written,
        "no_anchor": no_anchor,
        "no_dimensions": too_few,
        "samples": samples,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
