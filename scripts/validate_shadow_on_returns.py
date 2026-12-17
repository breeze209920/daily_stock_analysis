# -*- coding: utf-8 -*-
"""跑一轮影子权重的真实收益验证（旁路证据升级，默认纯只读）。

对旁路评分账本命中、且有 completed outcome（真实前瞻收益）的信号，
用生产权重与影子权重的 composite 分各自对真实收益求 rank_ic，裁决谁更准。

默认**只读**：不写任何账本、不写生产权重、不改决策信号、不注册路由。
显式 ``--record`` 时，另把本轮结果追加到独立的验证历史账本
``shadow_validation_history.jsonl``（只写该文件、幂等、可删即回滚），
用于观察 IC 差异是否随样本积累而扩大——仍不碰生产权重与评分路径。

用法::

    python scripts/validate_shadow_on_returns.py            # 只读验证
    python scripts/validate_shadow_on_returns.py --record   # 验证并记录历史（幂等）
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description="影子权重真实收益验证（默认只读）")
    parser.add_argument(
        "--record",
        action="store_true",
        help="把本轮结果追加到独立验证历史账本（只写该账本、幂等；不碰生产权重）",
    )
    args = parser.parse_args()

    from sqlalchemy import select

    from src.config import Config
    from src.quant_lab.shadow_score import ShadowScoreLedger, parse_dimensions
    from src.quant_lab.shadow_validation import validate_shadow_on_returns
    from src.quant_lab.strength import load_weights
    from src.storage import DatabaseManager, DecisionSignalOutcomeRecord, DecisionSignalRecord

    Config.reset_instance()
    DatabaseManager.reset_instance()
    db = DatabaseManager.get_instance()

    ledger = ShadowScoreLedger()
    rows = ledger._read_all()
    if not rows:
        print(json.dumps({"error": "旁路账本为空，先跑 run_shadow_score.py"}, ensure_ascii=False))
        return 0
    shadow_weights = rows[-1].get("shadow_weights")
    if not isinstance(shadow_weights, dict):
        print(json.dumps({"error": "旁路账本无 shadow_weights"}, ensure_ascii=False))
        return 0
    production_weights = load_weights()

    signal_ids = sorted({int(r["signal_id"]) for r in rows if r.get("signal_id") is not None})
    with db.get_session() as session:
        signal_rows = session.execute(
            select(DecisionSignalRecord.id, DecisionSignalRecord.dimensions_json).where(
                DecisionSignalRecord.id.in_(signal_ids)
            )
        ).all()
        dims_by_id = {int(sid): dims for sid, dims in signal_rows}
        outcome_rows = session.execute(
            select(
                DecisionSignalOutcomeRecord.signal_id,
                DecisionSignalOutcomeRecord.horizon,
                DecisionSignalOutcomeRecord.stock_return_pct,
            ).where(
                DecisionSignalOutcomeRecord.signal_id.in_(signal_ids),
                DecisionSignalOutcomeRecord.eval_status == "completed",
                DecisionSignalOutcomeRecord.stock_return_pct.is_not(None),
            )
        ).all()

    samples = []
    by_horizon: dict[str, list[dict]] = {}
    for sid, horizon, ret in outcome_rows:
        dims = parse_dimensions(dims_by_id.get(int(sid)))
        if dims is None:
            continue
        sample = {"scores": dims, "next_return_pct": float(ret)}
        samples.append(sample)
        by_horizon.setdefault(str(horizon), []).append(sample)

    overall = validate_shadow_on_returns(samples, production_weights, shadow_weights)
    per_horizon = {
        hz: validate_shadow_on_returns(items, production_weights, shadow_weights)
        for hz, items in sorted(by_horizon.items())
    }
    report = {
        "readonly": not args.record,
        "weights_written": False,
        "production_weights_untouched": True,
        "shadow_source": "旁路账本最新 shadow_weights",
        "ledger_records": len(rows),
        "outcome_samples": len(samples),
        "production_weights": production_weights,
        "shadow_weights": shadow_weights,
        "overall": overall,
        "per_horizon": per_horizon,
    }
    if args.record:
        from src.quant_lab.validation_history import ValidationHistoryLedger

        history = ValidationHistoryLedger()
        saved = history.append(report)
        report["history_append"] = {
            "appended": saved.get("appended"),
            "record_identity": saved.get("record_identity"),
            "ledger_path": str(history.ledger_path),
        }
        report["history_trend"] = history.trend()

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
