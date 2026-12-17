# -*- coding: utf-8 -*-
"""跑一轮旁路影子评分对照（受控灰度第 1 档，默认 dry-run）。

扫描 ``decision_signals`` 中带真实四维分快照（dimensions_json）的信号，
按确定性小流量分流（优先 prediction_id；存量信号该键为 NULL，降级用 signal:{id}，
同一信号恒定命中），对每条命中信号用生产权重与影子权重各算一次 composite 分，
差值写入独立旁路账本 ``shadow_score_shadow.jsonl``。

影子权重来源：S4 版本账本中最近一条 ``kind=shadow`` 的已登记版本（经 A/B 准入），
不臆造；生产权重来自 ``load_weights()``（生产文件通常不存在→默认权重）。

红线：
- **默认 dry-run**：不带 ``--confirm`` 只预览，不写任何账本；
- **双重确认**：``--confirm`` 还需 ``SHADOW_SCORE_ENABLED=true`` 才写（开关默认关闭）；
- **只对照不生效**：不 import save_weights、不改 strength_weights.json、
  不改决策信号 score/action、不注册 API 路由。

用法::

    python scripts/run_shadow_score.py                          # 预览（dry-run）
    SHADOW_SCORE_ENABLED=true python scripts/run_shadow_score.py --confirm --limit 1000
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


def _shadow_weights(ledger) -> dict | None:
    """取最近一条 shadow 版本的权重；无则 None（不臆造影子权重）。"""
    for row in ledger.list_versions(limit=100):
        if str(row.get("kind") or "") == "shadow" and isinstance(row.get("weights"), dict):
            return dict(row["weights"])
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="旁路影子评分对照（第 1 档灰度）")
    parser.add_argument("--limit", type=int, default=0, help="最多扫描信号数，0=不限")
    parser.add_argument("--traffic", type=float, default=None, help="灰度比例覆盖（默认读环境变量/0.05）")
    parser.add_argument("--confirm", action="store_true", help="实际写旁路账本；不带则仅预览")
    args = parser.parse_args()

    from sqlalchemy import select

    from src.config import Config
    from src.quant_lab.shadow_score import (
        ShadowScoreLedger,
        is_enabled,
        parse_dimensions,
        score_delta,
        traffic_gate,
    )
    from src.quant_lab.strength import load_weights
    from src.quant_lab.weight_versions import WeightVersionLedger
    from src.storage import DatabaseManager, DecisionSignalRecord

    Config.reset_instance()
    DatabaseManager.reset_instance()
    db = DatabaseManager.get_instance()

    versions = WeightVersionLedger()
    shadow_weights = _shadow_weights(versions)
    if shadow_weights is None:
        print(json.dumps({"error": "版本账本无 kind=shadow 的已登记权重，先跑闭环登记版本"}, ensure_ascii=False))
        return 0
    production_weights = load_weights()

    should_write = bool(args.confirm and is_enabled())
    if args.confirm and not is_enabled():
        print(json.dumps({"error": "--confirm 需 SHADOW_SCORE_ENABLED=true（开关默认关闭）"}, ensure_ascii=False))
        return 0

    ledger = ShadowScoreLedger()
    scanned = 0
    with_dims = 0
    in_traffic = 0
    scored = 0
    skipped_bad = 0
    appended = 0
    deduped = 0
    samples = []
    deltas: list[float] = []
    global_limit = args.limit if args.limit > 0 else None

    with db.get_session() as session:
        query = (
            select(
                DecisionSignalRecord.id,
                DecisionSignalRecord.prediction_id,
                DecisionSignalRecord.dimensions_json,
            )
            .where(DecisionSignalRecord.dimensions_json.is_not(None))
            .order_by(DecisionSignalRecord.id.asc())
        )
        if global_limit is not None:
            query = query.limit(global_limit)
        rows = session.execute(query).all()

    for row in rows:
        scanned += 1
        dims = parse_dimensions(row.dimensions_json)
        if dims is None:
            skipped_bad += 1
            continue
        with_dims += 1
        pid = str(row.prediction_id or "")
        # 存量信号 prediction_id 为 NULL，降级用 signal_id 分流（同一信号恒定命中）。
        if not traffic_gate(pid, args.traffic, signal_id=row.id):
            continue
        in_traffic += 1
        delta = score_delta(dims, production_weights, shadow_weights)
        if delta is None:
            skipped_bad += 1
            continue
        scored += 1
        deltas.append(float(delta["delta"]))
        if len(samples) < 5:
            samples.append(
                {
                    "signal_id": row.id,
                    "prediction_id": pid or None,
                    "score_before": delta["score_before"],
                    "score_after": delta["score_after"],
                    "delta": delta["delta"],
                }
            )
        if should_write:
            rec = ledger.append(
                {
                    "signal_id": row.id,
                    "prediction_id": pid or None,
                    "recorded_at": None,
                    "delta": delta["delta"],
                    "score_before": delta["score_before"],
                    "score_after": delta["score_after"],
                    "production_weights": delta["production_weights"],
                    "shadow_weights": delta["shadow_weights"],
                }
            )
            if rec.get("appended"):
                appended += 1
            else:
                deduped += 1

    report = {
        "dry_run": not should_write,
        "weights_written": False,
        "production_weights_untouched": True,
        "shadow_source": "weight_versions(kind=shadow, latest)",
        "traffic": args.traffic if args.traffic is not None else None,
        "scanned": scanned,
        "with_dimensions": with_dims,
        "in_traffic": in_traffic,
        "scored": scored,
        "skipped_bad_dimensions": skipped_bad,
        "ledger_appended": appended,
        "ledger_deduped": deduped,
        "mean_delta": round(sum(deltas) / len(deltas), 4) if deltas else None,
        "ledger_summary": ledger.summary(),
        "samples": samples,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
