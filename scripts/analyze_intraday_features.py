#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
特征归因分析（阶段二 · 过度自信定位）
=====================================

从 intraday_eval_samples 逐样本台账（含 features）出发，回答：
「为什么 50-60 档（弱看多）实际上涨率反而低于中性档？」
即找出哪些"加分特征"在特定分桶内实际预测力为负（负增益 → 过度自信来源）。

用法：
  python scripts/analyze_intraday_features.py --horizon 5
  python scripts/analyze_intraday_features.py --bucket "50-60" --min-n 30
  python scripts/analyze_intraday_features.py --out data/intraday_feature_attribution.json

产出：控制台表格 + 机器可读 JSON（供后续评分权重迭代参考）。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.utils.data_processing import safe_json_loads  # noqa: E402

from sqlalchemy import select  # noqa: E402

from src.config import setup_env  # noqa: E402

setup_env()

from src.storage import DatabaseManager, IntradayEvalSample  # noqa: E402

# 分桶名与 _bucket_for_score（score 0-100）口径一致，供 CLI 选择桶名使用
BANDS = [
    ("0-50", 0.0, 50.0),
    ("50-60", 50.0, 60.0),
    ("60-70", 60.0, 70.0),
    ("70-80", 70.0, 80.0),
    ("80-100", 80.0, 101.0),
]


def normalize_feature(feature: str) -> str:
    """特征模板归一化：剥离括号内的参数与分值，保留语义模板。

    例：'放量上攻(量比2.1)(+10)' → '放量上攻'
        'RSI超卖反弹(30)(+8)'    → 'RSI超卖反弹'
        '形态[早晨之星](+6)'      → '形态[早晨之星]'
    """
    f = re.sub(r"\([-+]?\d+(\.\d+)?\)", "", feature)   # (+8) (-6) (2.1)
    f = re.sub(r"\([^)]*\)", "", f)                    # (量比2.1) (RR=1.2<1.5) (2.1σ)
    return f.strip()


def load_samples(horizon: int, codes: Optional[List[str]]) -> List[Dict[str, Any]]:
    db = DatabaseManager.get_instance()
    stmt = select(IntradayEvalSample).where(IntradayEvalSample.horizon_bars == horizon)
    with db.get_session() as session:
        rows = session.execute(stmt).scalars().all()
    out = []
    for r in rows:
        if r.future_return is None:
            continue
        if codes and r.code not in codes:
            continue
        feats = safe_json_loads(r.features, [])
        out.append({
            "prob": float(r.probability_up),
            "score": float(r.score),
            "ret": float(r.future_return),
            "label": 1 if r.future_return > 0 else 0,
            "features": [normalize_feature(str(f)) for f in feats],
            "code": r.code,
        })
    return out


def _bucket_for_score(score: float) -> str:
    """按 score（0-100 评分）分桶。"""
    if score >= 80:
        return "80-100"
    if score >= 70:
        return "70-80"
    if score >= 60:
        return "60-70"
    if score >= 50:
        return "50-60"
    return "0-50"


def analyze_bucket(samples: List[Dict[str, Any]], bucket: str, min_n: int) -> Dict[str, Any]:
    group = [s for s in samples if _bucket_for_score(s["score"]) == bucket]
    base_up = sum(s["label"] for s in group) / len(group) if group else None
    base_ret = sum(s["ret"] for s in group) / len(group) if group else None

    feat_stats: Dict[str, Dict[str, float]] = {}
    for s in group:
        for f in s["features"]:
            if not f:
                continue
            st = feat_stats.setdefault(f, {"n": 0, "up": 0, "ret": 0.0})
            st["n"] += 1
            st["up"] += s["label"]
            st["ret"] += s["ret"]
    rows = []
    for f, st in feat_stats.items():
        if st["n"] < min_n:
            continue
        up_rate = st["up"] / st["n"]
        gain = (up_rate - base_up) if base_up is not None else None
        rows.append({
            "feature": f,
            "n": int(st["n"]),
            "up_rate": round(up_rate, 4),
            "avg_return": round(st["ret"] / st["n"], 4),
            "gain": round(gain, 4) if gain is not None else None,
            "verdict": "negative_gain" if gain is not None and gain <= -0.05 else
                       "positive_gain" if gain is not None and gain >= 0.05 else "neutral",
        })
    rows.sort(key=lambda r: r["gain"] if r["gain"] is not None else 0)
    return {
        "bucket": bucket,
        "n": len(group),
        "base_up_rate": round(base_up, 4) if base_up is not None else None,
        "base_avg_return": round(base_ret, 4) if base_ret is not None else None,
        "features": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="分钟级预测特征归因（过度自信定位）")
    parser.add_argument("--horizon", type=int, default=5)
    parser.add_argument("--bucket", default="", help="指定分桶（默认全部分析）")
    parser.add_argument("--min-n", type=int, default=30, help="特征最小样本数")
    parser.add_argument("--codes", default="", help="限定代码（逗号分隔）")
    parser.add_argument("--out", default=str(ROOT / "data" / "intraday_feature_attribution.json"),
                        help="机器可读输出路径（默认 data/intraday_feature_attribution.json）")
    args = parser.parse_args()

    samples = load_samples(
        horizon=args.horizon,
        codes=[c.strip() for c in args.codes.split(",") if c.strip()] or None,
    )
    print(f"样本数: {len(samples)}（horizon={args.horizon}，min_n={args.min_n}）")
    if not samples:
        print("无可用样本")
        return 0

    buckets = [args.bucket] if args.bucket else [b[0] for b in BANDS]
    report: Dict[str, Any] = {
        "horizon": args.horizon,
        "min_n": args.min_n,
        "generated_at": __import__("time").strftime("%Y-%m-%dT%H:%M:%S"),
        "buckets": {},
        "overconfident_features": [],
    }
    for bucket in buckets:
        res = analyze_bucket(samples, bucket, args.min_n)
        report["buckets"][bucket] = res
        base = res["base_up_rate"]
        print(f"\n桶 {bucket}  n={res['n']}  基准上涨率={base:.1%}  基准均收益={res['base_avg_return']:.2f}%" if base is not None
              else f"\n桶 {bucket}  n={res['n']}")
        neg = [r for r in res["features"] if r["verdict"] == "negative_gain"]
        pos = [r for r in res["features"] if r["verdict"] == "positive_gain"]
        if neg:
            print("  ▼ 负增益（过度自信嫌疑，出现时上涨率显著低于桶基准）:")
            for r in neg[:8]:
                print(f"    {r['feature']:<28} n={r['n']:<5} 上涨率={r['up_rate']:.1%} "
                      f"均收益={r['avg_return']:.2f}% 增益={r['gain']:+.1%}")
            report["overconfident_features"].extend(
                {**r, "bucket": bucket} for r in neg)
        if pos:
            print("  ▲ 正增益（有效预测力）:")
            for r in pos[:5]:
                print(f"    {r['feature']:<28} n={r['n']:<5} 上涨率={r['up_rate']:.1%} 增益={r['gain']:+.1%}")

    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n机器可读输出: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
