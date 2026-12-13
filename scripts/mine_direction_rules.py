# -*- coding: utf-8 -*-
"""方向信号挖掘：训练段找条件优势，样本外段复核（只读样本缓存，不改线上口径）。

输入 ``scripts/diagnose_direction.py --samples-out`` 产出的缓存；按日期切分为
训练段 / 样本外段，做三件事：

1. 单条件胜率扫描：哪些因子状态下次日上涨率显著偏离整体基准；
2. 线性打分组合：用训练段 IC 定符号与权重，看分位分层的样本外单调性；
3. 置信度/弃权权衡：只在打分绝对值超阈值时给方向，输出「覆盖率 vs 命中率」曲线。

结论只用于**设计与标定** ``src.services.ohlc_direction``，不自动改线上默认。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

DEFAULT_CACHE = REPO / "data" / "quant_lab" / "direction_samples.json"


def zscore(value: Optional[float], mean: float, std: float) -> float:
    if value is None or not math.isfinite(value) or std <= 0:
        return 0.0
    return max(-3.0, min(3.0, (value - mean) / std))


def stats(values: Sequence[Optional[float]]) -> Tuple[float, float]:
    clean = [v for v in values if v is not None and math.isfinite(v)]
    if not clean:
        return 0.0, 1.0
    mean = sum(clean) / len(clean)
    var = sum((v - mean) ** 2 for v in clean) / len(clean)
    return mean, math.sqrt(var) or 1.0


def corr(xs: Sequence[float], ys: Sequence[float]) -> float:
    n = min(len(xs), len(ys))
    if n < 30:
        return 0.0
    mx, my = sum(xs[:n]) / n, sum(ys[:n]) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs[:n], ys[:n], strict=False))
    den = math.sqrt(sum((x - mx) ** 2 for x in xs[:n]) * sum((y - my) ** 2 for y in ys[:n]))
    return num / den if den > 0 else 0.0


def hit_rate(rows: Sequence[Dict[str, Any]]) -> Optional[float]:
    if not rows:
        return None
    hits = sum(1 for r in rows if (r["next_return_pct"] > 0) == (r["predict_up"] > 0))
    return round(hits / len(rows) * 100, 2)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache", default=str(DEFAULT_CACHE))
    parser.add_argument("--split", default="", help="训练/样本外切分日期 (YYYY-MM-DD)")
    args = parser.parse_args()

    raw = json.loads(Path(args.cache).read_text(encoding="utf-8"))
    rows: List[Dict[str, Any]] = []
    for item in raw:
        ret = item["next_return_pct"]
        if abs(ret) < 0.2:  # 与 verify_forecast 的有效方向日口径一致
            continue
        row: Dict[str, Any] = {
            "code": item["code"], "date": item["date"],
            "next_return_pct": ret,
            "predict_up": 1.0 if item["pred_change_pct"] > 0 else -1.0,
            "current_hit": bool(item["direction_ok"]),
        }
        row.update(item["features"])
        rows.append(row)

    dates = sorted({r["date"] for r in rows})
    split = args.split or dates[len(dates) // 2]
    train = [r for r in rows if r["date"] <= split]
    test = [r for r in rows if r["date"] > split]
    base_up = sum(1 for r in rows if r["next_return_pct"] > 0) / len(rows) * 100
    print(f"样本={len(rows)} 训练={len(train)} 样本外={len(test)} 切分={split} 基准上涨率={base_up:.2f}%")
    print(f"当前模型命中率(全/训练/样本外): "
          f"{sum(1 for r in rows if r['current_hit']) / len(rows) * 100:.2f} / "
          f"{sum(1 for r in train if r['current_hit']) / len(train) * 100:.2f} / "
          f"{sum(1 for r in test if r['current_hit']) / len(test) * 100:.2f}")

    feature_names = sorted(set(rows[0].keys()) - {"code", "date", "next_return_pct", "predict_up", "current_hit", "direction_ok", "signal_action"})

    # ── 1. 单条件胜率扫描（训练段找优势，样本外复核） ──────────────────────
    conditions: List[Tuple[str, Any]] = []
    for name in feature_names:
        vals = [r.get(name) for r in train]
        clean = [v for v in vals if v is not None and math.isfinite(v)]
        if len(clean) < 200:
            continue
        uniq = set(round(v, 4) for v in clean)
        if uniq.issubset({0.0, 1.0, -1.0}):
            for val in (1.0, -1.0):
                conditions.append((f"{name}=={val}", lambda r, n=name, v=val: r.get(n) == v))
            continue
        ordered = sorted(clean)
        q1 = ordered[len(ordered) // 4]
        q3 = ordered[len(ordered) * 3 // 4]
        conditions.append((f"{name}<=Q1({q1:.2f})", lambda r, n=name, v=q1: (
            r.get(n) is not None and r.get(n) <= v)))
        conditions.append((f"{name}>=Q3({q3:.2f})", lambda r, n=name, v=q3: (
            r.get(n) is not None and r.get(n) >= v)))

    scanned = []
    for label, fn in conditions:
        tr = [r for r in train if fn(r)]
        te = [r for r in test if fn(r)]
        if len(tr) < 120 or len(te) < 40:
            continue
        tr_up = sum(1 for r in tr if r["next_return_pct"] > 0) / len(tr) * 100
        te_up = sum(1 for r in te if r["next_return_pct"] > 0) / len(te) * 100
        scanned.append((label, len(tr), round(tr_up, 2), len(te), round(te_up, 2)))
    bullish = sorted(scanned, key=lambda x: -(x[2] + x[4]))
    bearish = sorted(scanned, key=lambda x: (x[2] + x[4]))
    print("\n[训练段看涨优势 TOP / 样本外复核] 条件, 训练n, 训练涨%, 测试n, 测试涨%")
    for row in bullish[:12]:
        print("  ", row)
    print("[训练段看跌优势 TOP / 样本外复核]")
    for row in bearish[:12]:
        print("  ", row)
    consistent = [r for r in scanned if (r[2] - base_up) * (r[4] - base_up) > 0
                  and abs(r[2] - base_up) >= 2.5 and abs(r[4] - base_up) >= 1.5]
    print(f"\n两段同向且训练偏离>=2.5pt、样本外偏离>=1.5pt 的条件数: {len(consistent)}")
    for row in sorted(consistent, key=lambda x: -abs(x[2] - base_up))[:15]:
        print("  ", row)

    # ── 2. 训练段 IC 加权线性打分 ────────────────────────────────────────
    ic = {}
    for name in feature_names:
        ic[name] = corr([r.get(name) or 0.0 for r in train],
                        [r["next_return_pct"] for r in train])
    # 只保留 |IC| 达阈值的特征，避免噪声堆叠
    picked = {n: v for n, v in ic.items() if abs(v) >= 0.015}
    print(f"\n入选特征(|训练IC|>=0.015, {len(picked)}): "
          + ", ".join(f"{n}:{v:+.3f}" for n, v in sorted(picked.items(), key=lambda x: -abs(x[1]))))
    means = {n: stats([r.get(n) for r in train]) for n in picked}

    def score_of(r: Dict[str, Any]) -> float:
        total = 0.0
        for name, weight in picked.items():
            mean, std = means[name]
            total += weight * zscore(r.get(name), mean, std)
        return total

    for r in rows:
        r["score"] = score_of(r)
        r["predict_up"] = 1.0 if r["score"] > 0 else -1.0

    def quantile_table(pool: Sequence[Dict[str, Any]], label: str) -> None:
        ordered = sorted(pool, key=lambda r: r["score"])
        size = len(ordered) // 5
        print(f"  [{label}] 打分五分位 → 上涨率 / 平均次日收益")
        for i in range(5):
            chunk = ordered[i * size: (i + 1) * size] if i < 4 else ordered[i * size:]
            up = sum(1 for r in chunk if r["next_return_pct"] > 0) / len(chunk) * 100
            mean = sum(r["next_return_pct"] for r in chunk) / len(chunk)
            print(f"    Q{i+1}: n={len(chunk)} up={up:.2f}% mean={mean:+.4f}% "
                  f"score=[{chunk[0]['score']:+.3f},{chunk[-1]['score']:+.3f}]")
        print(f"    IC打分整体命中率: {hit_rate(pool):.2f}%")

    quantile_table(train, "训练")
    quantile_table(test, "样本外")

    # ── 3. 弃权阈值：覆盖率 vs 命中率 ──────────────────────────────────────
    scores = sorted(abs(r["score"]) for r in train)
    print("\n[弃权阈值 → 覆盖/命中] 阈值, 训练覆盖%, 训练命中%, 样本外覆盖%, 样本外命中%")
    for pct in (50, 60, 70, 80, 90):
        threshold = scores[int(len(scores) * pct / 100)]
        out = []
        for pool in (train, test):
            active = [r for r in pool if abs(r["score"]) >= threshold]
            out.append((round(len(active) / len(pool) * 100, 2), hit_rate(active)))
        print(f"  p{pct} thr={threshold:.3f}: 训练 {out[0][0]}%/{out[0][1]}%, "
              f"样本外 {out[1][0]}%/{out[1][1]}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
