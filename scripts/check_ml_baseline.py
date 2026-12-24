#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ML 准确率回归门禁（本地/发布前可复现，复用 bench_ml_prediction 的同队列对比）。

与 docs/eval-baseline/ml-baseline.json 固化的 688 窗口基线对比：
  - 准确率下降 > accuracy_drop_pp_max（默认 3pp）→ 违规
  - Brier 上升 > brier_rise_max（默认 0.02）→ 违规
  - 覆盖率 < coverage_min（默认 0.9）→ 违规

`bench_ml_prediction.compare()` 强制校验同队列（window/stride/files/rows/labels），
队列变化时直接抛错，杜绝跨数据集比对。

用法：
  python3 scripts/check_ml_baseline.py --snapshot <current.json>   # 对比已有快照（快）
  python3 scripts/check_ml_baseline.py                             # 实时重跑基准后对比（约 84s）
  python3 scripts/check_ml_baseline.py --self-test                 # 用基线自比验证零误报

说明：data/quant_lab/bars/ 被 gitignore，CI 无该数据集，故本门禁为本地/发布前
可复现锚点，不挂 CI 阻断；数据入库（或作为 Actions artifact）后再评估接入 CI。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.bench_ml_prediction import compare, evaluate  # noqa: E402

BASELINE = ROOT / "docs" / "eval-baseline" / "ml-baseline.json"


def evaluate_regression(report: Dict[str, Any], thresholds: Dict[str, float]) -> List[str]:
    """按阈值判定 compare() 输出是否劣化；返回违规列表。"""
    violations: List[str] = []
    acc_drop = -float(report["accuracy_delta_pp"])
    if acc_drop > thresholds["accuracy_drop_pp_max"]:
        violations.append(
            f"准确率下降 {acc_drop:.2f}pp > 阈值 {thresholds['accuracy_drop_pp_max']}pp"
        )
    brier_rise = float(report["brier_delta"])
    if brier_rise > thresholds["brier_rise_max"]:
        violations.append(
            f"Brier 上升 {brier_rise:.4f} > 阈值 {thresholds['brier_rise_max']}"
        )
    coverage = float(report["coverage"][1])
    if coverage < thresholds["coverage_min"]:
        violations.append(
            f"预测覆盖率 {coverage:.3f} < 阈值 {thresholds['coverage_min']}"
        )
    return violations


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, help="当前快照 JSON（不提供则实时重跑基准）")
    parser.add_argument("--directory", type=Path, default=ROOT / "data" / "quant_lab" / "bars")
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    parser.add_argument("--self-test", action="store_true", help="用基线自比验证零误报")
    args = parser.parse_args()

    payload = json.loads(args.baseline.read_text(encoding="utf-8"))
    base_snapshot = payload["snapshot"]
    thresholds = payload["thresholds"]

    if args.self_test:
        current = base_snapshot
    elif args.snapshot:
        current = json.loads(args.snapshot.read_text(encoding="utf-8"))
    else:
        current = evaluate(args.directory)

    report = compare(base_snapshot, current)
    violations = evaluate_regression(report, thresholds)
    print(
        f"[ml-baseline] n={report['after']['n']} "
        f"accuracy={report['after']['accuracy']:.4f} (delta {report['accuracy_delta_pp']:+.2f}pp) "
        f"brier={report['after']['brier']:.4f} (delta {report['brier_delta']:+.4f})"
    )
    if violations:
        for v in violations:
            print(f"[ml-baseline] ❌ {v}", file=sys.stderr)
        return 1
    print("[ml-baseline] ✅ 准确率回归门禁通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
