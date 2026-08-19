#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""预测精准率基线快照与劣化对比（P0 精准率验证机制）。

用法:
  # 生成基线快照（真实 DB，默认 data/stock_analysis.db）
  python3 scripts/eval_baseline.py --out docs/eval-baseline/eval-baseline-YYYYMMDD.json

  # 对比当前指标与基线，关键命中率劣化即退出码 1（供部署后巡检/CI 后置门槛）
  python3 scripts/eval_baseline.py --compare docs/eval-baseline/eval-baseline-20260816.json

  # dry-run：不连 DB，仅校验输出 schema（CI 用，仅需标准库）
  python3 scripts/eval_baseline.py --dry-run --out /tmp/baseline.json

对比规则（纯函数 compare_metrics，可单测）：
  对累计 short/medium 及 by_direction 的每个 hit_rate 指标，
  当基线样本数 >= min_samples 时，若当前命中率较基线下降超过
  hit_rate_drop_pp（默认 3 个百分点）即判定劣化；
  对 reverse_deviation_rate 指标，若当前反向偏离率较基线上升超过
  reverse_rate_rise_pp（默认 2 个百分点）即判定劣化。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List

SCHEMA_VERSION = 1
DEFAULT_DROP_PP = 3.0
DEFAULT_REVERSE_RISE_PP = 2.0
DEFAULT_MIN_SAMPLES = 20

# 允许从仓库任意目录直接运行：`python3 scripts/eval_baseline.py`
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


def build_empty_baseline(until: str | None = None) -> Dict[str, Any]:
    """无 DB 的最小基线（schema 校验用）。"""
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "until": until or date.today().isoformat(),
        "summary": {
            "verified": 0,
            "pending": 0,
            "cumulative": {
                "short_term": {"samples": 0, "directional": 0, "hit_rate": None, "reverse_deviation_rate": None, "avg_return": None},
                "medium_term": {"samples": 0, "directional": 0, "hit_rate": None, "reverse_deviation_rate": None, "avg_return": None},
                "by_direction": {"short_term": {}, "medium_term": {}},
            },
        },
    }


def _flatten(prefix: str, value: Any, out: Dict[str, Any]) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            _flatten(f"{prefix}.{k}", v, out)
    else:
        out[prefix] = value


def extract_cumulative_metrics(payload: Dict[str, Any]) -> Dict[str, Any]:
    """将基线/当前 payload 摊平为点号键（如 summary.cumulative.short_term.hit_rate）。"""
    out: Dict[str, Any] = {}
    summary = payload.get("summary") or {}
    _flatten("summary.cumulative", summary.get("cumulative") or {}, out)
    out["summary.verified"] = summary.get("verified", 0)
    out["summary.pending"] = summary.get("pending", 0)
    return out


def compare_metrics(
    current: Dict[str, Any],
    baseline: Dict[str, Any],
    hit_rate_drop_pp: float = DEFAULT_DROP_PP,
    reverse_rate_rise_pp: float = DEFAULT_REVERSE_RISE_PP,
    min_samples: int = DEFAULT_MIN_SAMPLES,
) -> List[str]:
    """返回劣化说明列表；无劣化返回空列表。

    - hit_rate：当前值较基线下降超过 hit_rate_drop_pp 即劣化；
    - reverse_deviation_rate：当前值较基线上升超过 reverse_rate_rise_pp 即劣化；
    - 基线对应 .directional 样本小于 min_samples 时跳过（样本不足不判定）；
    - 当前值为 None（无样本）时视为劣化（有基线经验却无当前验证样本）。
    """
    cur = extract_cumulative_metrics(current)
    base = extract_cumulative_metrics(baseline)
    violations: List[str] = []
    for key, base_val in base.items():
        if key.endswith(".hit_rate"):
            samples_key = key.replace(".hit_rate", ".directional")
            base_samples = base.get(samples_key, 0)
            if not isinstance(base_samples, (int, float)) or base_samples < min_samples:
                continue
            if base_val is None:
                continue
            cur_val = cur.get(key)
            if cur_val is None:
                violations.append(f"{key}: 基线 {base_val}% 但当前无验证样本")
                continue
            if isinstance(base_val, (int, float)) and isinstance(cur_val, (int, float)):
                if cur_val < base_val - hit_rate_drop_pp:
                    violations.append(
                        f"{key}: {cur_val}% < 基线 {base_val}% - {hit_rate_drop_pp}pp"
                    )
        elif key.endswith(".reverse_deviation_rate"):
            samples_key = key.replace(".reverse_deviation_rate", ".directional")
            base_samples = base.get(samples_key, 0)
            if not isinstance(base_samples, (int, float)) or base_samples < min_samples:
                continue
            if base_val is None:
                continue
            cur_val = cur.get(key)
            if cur_val is None:
                violations.append(f"{key}: 基线 {base_val}% 但当前无验证样本")
                continue
            if isinstance(base_val, (int, float)) and isinstance(cur_val, (int, float)):
                if cur_val > base_val + reverse_rate_rise_pp:
                    violations.append(
                        f"{key}: {cur_val}% > 基线 {base_val}% + {reverse_rate_rise_pp}pp"
                    )
    return violations


def _load_baseline(path: Path) -> Dict[str, Any]:
    with path.open(encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"基线文件 schema 不匹配: {path}")
    return data


def _compute_current_payload() -> Dict[str, Any]:
    """真实 DB 聚合（懒加载，避免 CI dry-run 依赖重库）。"""
    from api.v1.endpoints.evaluation_metrics import build_metrics_payload
    from src.services.prediction_verification_service import PredictionVerificationService

    payload = build_metrics_payload(PredictionVerificationService())
    payload.pop("error", None)
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="", help="基线输出 JSON 路径")
    parser.add_argument("--compare", default="", help="对比基线 JSON 路径")
    parser.add_argument("--dry-run", action="store_true", help="不连 DB，仅输出空 schema")
    parser.add_argument("--hit-rate-drop-pp", type=float, default=DEFAULT_DROP_PP)
    parser.add_argument("--min-samples", type=int, default=DEFAULT_MIN_SAMPLES)
    args = parser.parse_args()

    if args.compare:
        baseline_path = Path(args.compare)
        current = _compute_current_payload()
        violations = compare_metrics(current, _load_baseline(baseline_path), args.hit_rate_drop_pp, args.min_samples)
        print(json.dumps({"compared_baseline": str(baseline_path), "violations": violations}, ensure_ascii=False, indent=2))
        if violations:
            print("评估劣化：命中率较基线显著下降", file=sys.stderr)
            return 1
        return 0

    payload = build_empty_baseline() if args.dry_run else _compute_current_payload()
    out_path = args.out or f"docs/eval-baseline/eval-baseline-{date.today().isoformat()}.json"
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"baseline written: {path}")
    print(json.dumps(extract_cumulative_metrics(payload), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
