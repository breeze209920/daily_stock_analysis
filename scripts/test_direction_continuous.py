# -*- coding: utf-8 -*-
"""连续型方向校准网格：训练段扫参、样本外复核（只读缓存）。

把方向层设计为「四价隐含方向 + 有界状态修正」的连续打分，避免硬阈值过拟合。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

REPO = Path(__file__).resolve().parent.parent
CACHE = REPO / "data" / "quant_lab" / "direction_samples.json"


def prep() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    raw = json.loads(CACHE.read_text(encoding="utf-8"))
    rows = [{**{k: v for k, v in r.items() if k != "features"}, **(r.get("features") or {})}
            for r in raw]
    rows = [r for r in rows if abs(r["next_return_pct"]) >= 0.2]
    dates = sorted({r["date"] for r in rows})
    split = dates[len(dates) // 2]
    return [r for r in rows if r["date"] <= split], [r for r in rows if r["date"] > split]


def score(r: Dict[str, Any], k_score: float, k_boll: float, k_dev: float) -> float:
    s = r["pred_change_pct"]
    s -= k_score * ((r.get("signal_score") or 50.0) - 50.0) / 50.0
    b = r.get("boll_pct_b")
    if b is not None:
        s -= k_boll * (b - 0.5)
    d = r.get("ma20_deviation_pct")
    if d is not None:
        s -= k_dev * max(-4.0, min(4.0, d))
    return s


def hit(pool: List[Dict[str, Any]], ks: float, kb: float, kd: float) -> float:
    n = sum(1 for r in pool if (score(r, ks, kb, kd) > 0) == (r["next_return_pct"] > 0))
    return round(n / len(pool) * 100, 2)


def main() -> int:
    train, test = prep()
    base_train, base_test = hit(train, 0, 0, 0), hit(test, 0, 0, 0)
    print(f"基线 训练={base_train} 样本外={base_test}")
    results = []
    for ks in (0.0, 0.1, 0.2, 0.3, 0.4, 0.6, 0.8, 1.0):
        for kb in (0.0, 0.2, 0.5):
            for kd in (0.0, 0.02, 0.05):
                results.append((ks, kb, kd, hit(train, ks, kb, kd), hit(test, ks, kb, kd)))
    print("\n[训练段 TOP12] k_score, k_boll, k_dev, 训练命中, 样本外命中")
    for row in sorted(results, key=lambda x: -x[3])[:12]:
        print("  ", row)
    print("\n[两段均值 TOP12（稳健优先）]")
    for row in sorted(results, key=lambda x: -(x[3] + x[4]) / 2)[:12]:
        print("  ", row)
    # 只扫 k_score 的单参数曲线（最简规则最不易过拟合）
    print("\n[仅 k_score 曲线]")
    for ks, kb, kd, a, b in results:
        if kb == 0 and kd == 0:
            print(f"  k_score={ks:.1f} 训练={a} 样本外={b}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
