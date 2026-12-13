# -*- coding: utf-8 -*-
"""方向信号层的正式 walk-forward A/B 验收（线上同链路，非样本缓存模拟）。

对 ``data/quant_lab/bars/*.csv`` 每只标的跑 ``run_walkforward``，分别用
``direction_mode="on"``（状态校准）与 ``"off"``（四价反推旧口径），报告：

* 方向命中率、有效方向日、覆盖率、恒定基线、按置信度分层；
* 四价 MAPE 是否因方向层受损（应当逐字段一致，因为方向层不改四价）；
* 训练段 / 样本外段切分复核，避免只看全样本得出过拟合结论。

用法：
    python scripts/evaluate_direction.py
    python scripts/evaluate_direction.py --out data/quant_lab/direction_eval.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from src.quant_lab.data import load_bars  # noqa: E402
from src.quant_lab.walkforward import run_walkforward  # noqa: E402

BARS_DIR = REPO / "data" / "quant_lab" / "bars"
SPLIT_DATE = "2025-07-24"


def _hit_stats(records: List[Dict[str, Any]], until: str = "", after: str = "") -> Dict[str, Any]:
    pool = [r for r in records if r.get("deviation", {}).get("direction_ok") is not None]
    if until:
        pool = [r for r in pool if str(r.get("next_date") or "") <= until]
    if after:
        pool = [r for r in pool if str(r.get("next_date") or "") > after]
    effective = [r for r in records if abs(float((r.get("deviation") or {}).get("actual_change_pct") or 0)) >= 0.2]
    if until:
        effective = [r for r in effective if str(r.get("next_date") or "") <= until]
    if after:
        effective = [r for r in effective if str(r.get("next_date") or "") > after]
    hits = sum(1 for r in pool if r["deviation"]["direction_ok"])
    up = sum(1 for r in effective
             if float((r.get("deviation") or {}).get("actual_change_pct") or 0) > 0)
    return {
        "effective_days": len(effective),
        "covered": len(pool),
        "hit_rate_pct": round(hits / len(pool) * 100, 2) if pool else None,
        "coverage_pct": round(len(pool) / len(effective) * 100, 2) if effective else None,
        "always_up_hit_rate_pct": round(up / len(effective) * 100, 2) if effective else None,
        "always_down_hit_rate_pct": round((len(effective) - up) / len(effective) * 100, 2) if effective else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    results: Dict[str, Any] = {"split_date": SPLIT_DATE, "per_code": [], "modes": {}}
    for mode in ("off", "on"):
        all_records: List[Dict[str, Any]] = []
        for path in sorted(BARS_DIR.glob("*.csv")):
            frame = load_bars(path)
            out = run_walkforward(frame, code=path.stem, direction_mode=mode)
            if not out.get("available"):
                continue
            records = out.get("records") or []
            all_records.extend(records)
            if mode == "on":
                results["per_code"].append({
                    "code": path.stem,
                    "steps": out["steps"],
                    "hit_rate_pct": (out["summary"] or {}).get("direction_hit_rate_pct"),
                    "close_mape_pct": ((out["summary"] or {}).get("fields") or {}).get("close", {}).get("mape_pct"),
                })
        # 按校准状态分层 + 弃权有效性：确认「能力弱时观望」不是白丢覆盖。
        by_state: Dict[str, List[bool]] = {}
        abstain_pool: List[Dict[str, Any]] = []
        for record in all_records:
            dev = record.get("deviation") or {}
            direction = record.get("direction") or {}
            if dev.get("direction_abstain"):
                abstain_pool.append(record)
            if dev.get("direction_ok") is not None:
                state = str((direction.get("calibration") or {}).get("state") or "unknown")
                by_state.setdefault(state, []).append(bool(dev["direction_ok"]))
        hypothetical_hits = 0
        for record in abstain_pool:
            dev = record.get("deviation") or {}
            label = (record.get("direction") or {}).get("label")
            actual_change = (dev.get("actual_change_pct") or 0)
            if abs(float(actual_change)) < 0.2:
                continue
            predicted_up = label == "up"
            hypothetical_hits += int(predicted_up == (float(actual_change) > 0))

        summary_fields = {}
        for key in ("open", "high", "low", "close"):
            vals = [float((r.get("deviation") or {}).get("fields", {}).get(key, {}).get("abs_dev_pct") or 0)
                    for r in all_records if (r.get("deviation") or {}).get("available")]
            summary_fields[key] = round(sum(vals) / len(vals), 3) if vals else None
        results["modes"][mode] = {
            "steps": len(all_records),
            "hit_all": _hit_stats(all_records),
            "hit_train": _hit_stats(all_records, until=SPLIT_DATE),
            "hit_oos": _hit_stats(all_records, after=SPLIT_DATE),
            "field_mape_pct": summary_fields,
            "hit_rate_by_calibration_state": {
                key: {"n": len(values), "hit_rate_pct": round(sum(values) / len(values) * 100, 2)}
                for key, values in by_state.items()
            },
            "abstain_diagnostics": {
                "abstained": len(abstain_pool),
                "hypothetical_hit_rate_if_covered_pct": round(
                    hypothetical_hits / len(abstain_pool) * 100, 2
                ) if abstain_pool else None,
            },
            "grades": {
                grade: sum(1 for r in all_records if (r.get("deviation") or {}).get("grade") == grade)
                for grade in ("精准", "标准", "偏离", "错误")
            },
        }

    off, on = results["modes"]["off"], results["modes"]["on"]
    results["conclusion"] = {
        "hit_rate_delta_all_pct": round((on["hit_all"]["hit_rate_pct"] or 0)
                                        - (off["hit_all"]["hit_rate_pct"] or 0), 2),
        "hit_rate_delta_train_pct": round((on["hit_train"]["hit_rate_pct"] or 0)
                                          - (off["hit_train"]["hit_rate_pct"] or 0), 2),
        "hit_rate_delta_oos_pct": round((on["hit_oos"]["hit_rate_pct"] or 0)
                                       - (off["hit_oos"]["hit_rate_pct"] or 0), 2),
        "four_price_unchanged": off["field_mape_pct"] == on["field_mape_pct"],
    }

    text = json.dumps(results, ensure_ascii=False, indent=2)
    print(text)
    if args.out:
        out_path = Path(args.out)
        if not out_path.is_absolute():
            out_path = REPO / out_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
        print(f"已写入 {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
