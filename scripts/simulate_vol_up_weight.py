#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""放量上攻分值下调的台账模拟：买入档命中率改动前后对比。

背景：5m 归因（§10.32）显示「放量上攻」特征命中率 43.1% 低于基线 48.5%，
引擎已把该特征分值从 +10 下调至默认 +5（INTRADAY_VOL_UP_SCORE 可回退）。
本脚本用 intraday_eval_samples 存量台账模拟下调后的分数重排：把含「放量上攻」
样本的分值减掉 (10 - new_score)，重算买入档（score≥70，与执行层同门槛）的
样本数与命中率，验证下调是否让买入档更贴近真实概率。

用法：
  python scripts/simulate_vol_up_weight.py --horizon 5 --new-score 5
  python scripts/simulate_vol_up_weight.py --write reports/vol_up_weight_sim_20260815.md
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import setup_env  # noqa: E402

setup_env()

from src.utils.data_processing import safe_json_loads
from src.storage import DatabaseManager, IntradayEvalSample  # noqa: E402

ENTRY_MIN_SCORE = 70.0
OLD_VOL_UP_SCORE = 10.0
VOL_UP_MARKER = "放量上攻"


def load_samples(horizon: int) -> List[Dict[str, Any]]:
    from sqlalchemy import select

    db = DatabaseManager.get_instance()
    stmt = select(IntradayEvalSample).where(IntradayEvalSample.horizon_bars == horizon)
    with db.get_session() as session:
        rows = session.execute(stmt).scalars().all()
    out = []
    for r in rows:
        if r.future_return is None:
            continue
        feats = safe_json_loads(r.features, [])
        out.append({
            "score": float(r.score),
            "ret": float(r.future_return),
            "hit": 1 if r.future_return > 0 else 0,
            "vol_up": any(VOL_UP_MARKER in str(f) for f in feats),
        })
    return out


def _band_stats(samples: List[Dict[str, Any]], key: str) -> Dict[str, Any]:
    n = len(samples)
    return {"n": n, "hit": sum(s["hit"] for s in samples) / n * 100 if n else float("nan"),
            "avg_ret": sum(s["ret"] for s in samples) / n if n else float("nan")}


def build_report(samples: List[Dict[str, Any]], new_score: float) -> Dict[str, Any]:
    base_buy = [s for s in samples if s["score"] >= ENTRY_MIN_SCORE]
    delta = OLD_VOL_UP_SCORE - new_score
    sim = [
        {**s, "score": s["score"] - delta} if s["vol_up"] else s
        for s in samples
    ]
    sim_buy = [s for s in sim if s["score"] >= ENTRY_MIN_SCORE]
    moved_out = [
        s for s in samples
        if s["vol_up"] and s["score"] >= ENTRY_MIN_SCORE
        and s["score"] - delta < ENTRY_MIN_SCORE
    ]
    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "new_score": new_score,
        "n": len(samples),
        "vol_up_n": sum(1 for s in samples if s["vol_up"]),
        "baseline": _band_stats(base_buy, "score"),
        "simulated": _band_stats(sim_buy, "score"),
        "moved_out_of_buy_band": len(moved_out),
        "moved_out_hit": sum(s["hit"] for s in moved_out) / len(moved_out) * 100 if moved_out else float("nan"),
    }


def render_md(r: Dict[str, Any]) -> str:
    def line(name, st):
        return f"| {name} | {int(st['n']):,} | {st['hit']:.1f}% | {st['avg_ret']:+.3f}% |"

    return "\n".join([
        "# 放量上攻分值下调模拟（intraday_eval_samples 台账）",
        "",
        f"- 生成时间：{r['generated_at']}；下调后分值 {r['new_score']:g}（原 {OLD_VOL_UP_SCORE:g}）",
        f"- 样本：{r['n']:,} 条；含「放量上攻」样本 {r['vol_up_n']:,} 条",
        "- 口径：仅按分数重排（不含 RR/量比/情绪等执行层附加门槛），买入档 = score≥70",
        "",
        "| 买入档（≥70） | 样本数 | 命中率 | 平均收益 |",
        "|---|---|---|---|",
        line("改动前", r["baseline"]),
        line("改动后（模拟）", r["simulated"]),
        "",
        f"- 因分值下调而移出买入档：{r['moved_out_of_buy_band']:,} 条，命中率 {r['moved_out_hit']:.1f}%",
        f"  （该批命中率 {'< 档内其余样本，移出正确' if r['moved_out_hit'] < r['baseline']['hit'] else '≥ 档内其余样本，需复核'}）",
    ])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--horizon", type=int, default=5)
    ap.add_argument("--new-score", type=float, default=5.0)
    ap.add_argument("--write", default=None)
    args = ap.parse_args()
    samples = load_samples(args.horizon)
    if not samples:
        print("无可用样本")
        return 0
    r = build_report(samples, args.new_score)
    md = render_md(r)
    print(md)
    if args.write:
        out = Path(args.write)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md, encoding="utf-8")
        print(f"\n已写入: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
