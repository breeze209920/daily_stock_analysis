# -*- coding: utf-8 -*-
"""检验「高置信方向子集」是否在训练段 / 样本外段同时稳定（防止过拟合式调参）。

只读 samples 缓存，扫描已有线上信号的分层，不构造新打分。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

REPO = Path(__file__).resolve().parent.parent
DEFAULT_CACHE = REPO / "data" / "quant_lab" / "direction_samples.json"


def hit(pool: Sequence[Dict[str, Any]]) -> Tuple[int, float, float]:
    if not pool:
        return 0, 0.0, 0.0
    n = len(pool)
    hits = sum(1 for r in pool if r["direction_ok"])
    up = sum(1 for r in pool if r["next_return_pct"] > 0) / n * 100
    return n, round(hits / n * 100, 2), round(up, 2)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache", default=str(DEFAULT_CACHE))
    parser.add_argument("--split", default="")
    args = parser.parse_args()
    rows = json.loads(Path(args.cache).read_text(encoding="utf-8"))
    # 缓存把特征放在 features 子字典里，这里摊平到顶层便于分层
    rows = [{**{k: v for k, v in r.items() if k != "features"},
             **(r.get("features") or {})} for r in rows]
    rows = [r for r in rows if abs(r["next_return_pct"]) >= 0.2]
    dates = sorted({r["date"] for r in rows})
    split = args.split or dates[len(dates) // 2]
    train = [r for r in rows if r["date"] <= split]
    test = [r for r in rows if r["date"] > split]
    print(f"切分={split} 训练={len(train)} 样本外={len(test)} "
          f"基线命中 训练={hit(train)[1]} 样本外={hit(test)[1]}")

    def cond(name: str, fn) -> None:
        a, b = fn(train), fn(test)
        na, ha, ua = hit(a)
        nb, hb, ub = hit(b)
        if na < 100 or nb < 80:
            return
        out.append((name, na, ha, nb, hb, round((ha + hb) / 2 - 51.2, 2), ua, ub))

    out: List[Tuple[Any, ...]] = []
    # 线上已有的预测强度 / 方向幅度
    for lo, hi in ((0, 0.2), (0.2, 0.4), (0.4, 0.7), (0.7, 99)):
        cond(f"|pred_change| in [{lo},{hi})",
             lambda p, lo=lo, hi=hi: [r for r in p if lo <= abs(r["pred_change_pct"]) < hi])
    for name, key in (("atr_pct", "atr_pct"), ("realized_vol_pct", "realized_vol_pct"),
                     ("boll_pct_b", "boll_pct_b"), ("boll_bandwidth_pct", "boll_bandwidth_pct"),
                     ("ma20_deviation_pct", "ma20_deviation_pct"), ("signal_score", "signal_score"),
                     ("volume_ratio_5d", "volume_ratio_5d"), ("ret5d_pct", "ret5d_pct")):
        vals = sorted(v for r in rows for v in [r.get(key)]
                      if v is not None)
        if len(vals) < 500:
            continue
        q1, _, q3 = vals[len(vals) // 4], vals[len(vals) // 2], vals[len(vals) * 3 // 4]
        for label, lo, hi in (("<Q1", -1e9, q1), ("Q1-Q3", q1, q3), (">Q3", q3, 1e9)):
            cond(f"{name} {label}({lo:.2f},{hi:.2f})",
                 lambda p, k=key, lo=lo, hi=hi: [
                     r for r in p if r.get(k) is not None
                     and lo <= r[k] < hi])
    # 信号状态组合
    for key, val in (("volume_surge", 1.0), ("volume_shrink", -1.0),
                     ("boll_squeeze", 1.0), ("boll_expansion", 1.0),
                     ("ma_bullish", 1.0), ("ma_bearish", -1.0),
                     ("near_swing_low", 1.0), ("near_swing_high", -1.0)):
        cond(f"{key}=={val}", lambda p, k=key, v=val: [
            r for r in p if r.get(k) == v])
    # 组合：放量 + 趋势排列 / 收口 + 贴近前低 等
    combos = [
        ("surge & ma_bullish", lambda r: r.get("volume_surge") == 1.0
         and r.get("ma_bullish") == 1.0),
        ("surge & ma_bearish", lambda r: r.get("volume_surge") == 1.0
         and r.get("ma_bearish") == -1.0),
        ("squeeze & near_low", lambda r: r.get("boll_squeeze") == 1.0
         and r.get("near_swing_low") == 1.0),
        ("expansion & surge", lambda r: r.get("boll_expansion") == 1.0
         and r.get("volume_surge") == 1.0),
        ("pred_up & surge", lambda r: r["pred_change_pct"] > 0
         and r.get("volume_surge") == 1.0),
        ("pred_down & surge", lambda r: r["pred_change_pct"] < 0
         and r.get("volume_surge") == 1.0),
        ("pred_up & shrink", lambda r: r["pred_change_pct"] > 0
         and r.get("volume_shrink") == -1.0),
    ]
    for name, fn in combos:
        cond(name, lambda p, fn=fn: [r for r in p if fn(r)])

    print("\n[两段命中率均 >=53% 的稳定子集] (名称, 训练n, 训练命中, 测试n, 测试命中, 平均超额, 训练涨%, 测试涨%)")
    stable = [r for r in out if r[2] >= 53 and r[4] >= 53]
    for r in sorted(stable, key=lambda x: -x[5]):
        print("  ", r)
    print(f"\n共 {len(stable)} 个；两段均 <48% 的反向稳定子集:")
    for r in sorted([r for r in out if r[2] < 48 and r[4] < 48], key=lambda x: x[5])[:10]:
        print("  ", r)
    print("\n[全部子集按两段平均命中排序 TOP10]")
    for r in sorted(out, key=lambda x: -(x[2] + x[4]) / 2)[:10]:
        print("  ", r)
    print("\n[全部子集按两段平均命中排序 BOTTOM10]")
    for r in sorted(out, key=lambda x: -(x[2] + x[4]) / 2)[-10:]:
        print("  ", r)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
