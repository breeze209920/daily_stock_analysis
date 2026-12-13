# -*- coding: utf-8 -*-
"""方向校准候选规则 A/B：训练段设计、样本外复核，同时报告覆盖率与命中率。

不改线上代码，只模拟「在四价隐含方向之外叠加一层方向信号」的效果。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple

REPO = Path(__file__).resolve().parent.parent
DEFAULT_CACHE = REPO / "data" / "quant_lab" / "direction_samples.json"


def evaluate(rows: List[Dict[str, Any]], calibrate: Callable[[Dict[str, Any]], str]) -> Tuple[float, float, int]:
    covered = [r for r in rows if calibrate(r) != "neutral"]
    if not covered:
        return 0.0, 0.0, 0
    hits = sum(1 for r in covered
               if (calibrate(r) == "up") == (r["next_return_pct"] > 0))
    return (round(len(covered) / len(rows) * 100, 2),
            round(hits / len(covered) * 100, 2), len(covered))


def base(r: Dict[str, Any]) -> str:
    return "up" if r["pred_change_pct"] > 0 else "down"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache", default=str(DEFAULT_CACHE))
    args = parser.parse_args()
    raw = json.loads(Path(args.cache).read_text(encoding="utf-8"))
    rows = [{**{k: v for k, v in r.items() if k != "features"}, **(r.get("features") or {})}
            for r in raw]
    rows = [r for r in rows if abs(r["next_return_pct"]) >= 0.2]
    dates = sorted({r["date"] for r in rows})
    split = dates[len(dates) // 2]
    train = [r for r in rows if r["date"] <= split]
    test = [r for r in rows if r["date"] > split]

    def f(r: Dict[str, Any], k: str) -> Any:
        return r.get(k)

    def near_low(r: Dict[str, Any]) -> bool:
        return f(r, "near_swing_low") == 1.0

    def low_state(r: Dict[str, Any]) -> bool:
        return (
            (f(r, "boll_pct_b") is not None and f(r, "boll_pct_b") <= 0.23)
            or (f(r, "ma20_deviation_pct") is not None and f(r, "ma20_deviation_pct") <= -2.47)
            or near_low(r)
        )

    def high_score(r: Dict[str, Any]) -> bool:
        return (f(r, "signal_score") or 50.0) >= 66.0

    candidates: List[Tuple[str, Callable[[Dict[str, Any]], str]]] = [
        ("C0 现有四价反推方向", base),
        ("C1 高评分→弃权", lambda r: "neutral" if high_score(r) else base(r)),
        ("C2 高评分且非低位→弃权", lambda r: "neutral" if high_score(r) and not low_state(r) else base(r)),
        ("C3 高评分且非低位→看跌", lambda r: "down" if high_score(r) and not low_state(r) else base(r)),
        ("C4 高评分→看跌", lambda r: "down" if high_score(r) else base(r)),
        ("C5 仅低位/高评分以外均弃权", lambda r: base(r) if (low_state(r) or high_score(r)) else "neutral"),
        ("C6 低位→看跌, 高评分→弃权", lambda r: (
            "down" if low_state(r) else ("neutral" if high_score(r) else base(r)))),
        ("C7 低位→看跌, 其余沿用", lambda r: "down" if low_state(r) else base(r)),
        ("C8 高评分且非低位→弃权; 低位→看跌", lambda r: (
            "down" if low_state(r) else ("neutral" if high_score(r) else base(r)))),
        ("C9 低位→看跌; 高评分→看跌", lambda r: "down" if low_state(r) or high_score(r) else base(r)),
    ]

    print(f"训练={len(train)} 样本外={len(test)} 切分={split}")
    print(f"{'规则':42s} {'训练覆盖':>9s} {'训练命中':>9s} {'样本外覆盖':>11s} {'样本外命中':>11s}")
    for name, fn in candidates:
        tc, th, _ = evaluate(train, fn)
        ec, eh, _ = evaluate(test, fn)
        print(f"{name:42s} {tc:8.2f}% {th:8.2f}% {ec:10.2f}% {eh:10.2f}%")

    # 组合细分：C8 按状态看命中
    print("\n[C8 分层明细]")
    for label, fn in (("低位/超跌", low_state), ("高评分(非低位)", lambda r: high_score(r) and not low_state(r)),
                      ("其余", lambda r: not low_state(r) and not high_score(r))):
        for pool_name, pool in (("训练", train), ("样本外", test)):
            sub = [r for r in pool if fn(r)]
            c, h, n = evaluate(sub, candidates[8][1])
            up = sum(1 for r in sub if r["next_return_pct"] > 0) / len(sub) * 100 if sub else 0
            print(f"  {label:14s} {pool_name}: n={len(sub)} 上涨率={up:.2f}% 覆盖={c}% 命中={h}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
