#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""5m 粒度追涨类规则验证：从 intraday_eval_samples 台账统计追涨型特征的命中率。

背景：四条铁律日线全市场回测（§10.31）显示追涨类规则（标准启动/主升浪/吸筹）
在日线粒度无正期望。本脚本用分钟级预测台账（intraday_eval_samples，5m/1m 回放）
验证同样的追涨逻辑在盘中粒度是否有边际，为「盘中执行层追涨信号是否需额外风控」
提供证据。

用法：
  python scripts/analyze_chase_rules_5m.py --horizon 5
  python scripts/analyze_chase_rules_5m.py --horizon 5 --write reports/intraday_chase_rules_5m_YYYYMMDD.md

输出：追涨类/风险类特征清单的命中率与平均收益，相对台账全样本基线的增益（pp）。
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.utils.data_processing import safe_json_loads  # noqa: E402

from src.config import setup_env  # noqa: E402

setup_env()

from src.storage import DatabaseManager, IntradayEvalSample  # noqa: E402

# 追涨类特征（与「量比定方向、换手定力度」的追涨语义对应）
CHASE_MARKERS = (
    "放量上攻",
    "放量滞涨",
    "向上偏离VWAP过高",
    "RSI超买",
    "形态[高位十字星]",
    "形态[大阳线]",
    "情绪高潮拦截",
    "深度情绪高潮",
)
# 风险类特征（对照：回避类在盘中是否同样负边际）
RISK_OFF_MARKERS = (
    "放量下跌",
    "形态[大阴线]",
    "形态[射击之星]",
    "MACD死叉",
    "短中动量一致向下",
)


def normalize_feature(feature: str) -> str:
    """特征模板归一化：剥离括号内参数与分值（与 analyze_intraday_features 同口径）。"""
    f = re.sub(r"\([-+]?\d+(\.\d+)?\)", "", feature)
    f = re.sub(r"\([^)]*\)", "", f)
    return f.strip()


def load_samples(horizon: int, codes: List[str] | None = None) -> List[Dict[str, Any]]:
    from sqlalchemy import select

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
            "ret": float(r.future_return),
            "label": 1 if r.future_return > 0 else 0,
            "features": [normalize_feature(str(f)) for f in feats],
            "code": r.code,
        })
    return out


def _stats(samples: List[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(samples)
    up = sum(s["label"] for s in samples)
    ret = sum(s["ret"] for s in samples)
    return {"n": n, "hit": up / n * 100 if n else float("nan"),
            "avg_ret": ret / n if n else float("nan")}


def build_report(samples: List[Dict[str, Any]], horizon: int) -> Dict[str, Any]:
    base = _stats(samples)
    groups = {
        "追涨类（chase）": CHASE_MARKERS,
        "风险类（risk-off）": RISK_OFF_MARKERS,
        "其余样本": (),
    }
    group_rows: Dict[str, Dict[str, Any]] = {}
    for name, markers in groups.items():
        if name == "其余样本":
            matched = set()
            for s in samples:
                matched.update(f for f in s["features"] if any(m in f for m in CHASE_MARKERS + RISK_OFF_MARKERS))
            sub = [s for s in samples if not any(m in s["features"] for m in CHASE_MARKERS + RISK_OFF_MARKERS)]
        else:
            sub = [s for s in samples if any(any(m in f for m in markers) for f in s["features"])]
        st = _stats(sub)
        st["gain_pp"] = st["hit"] - base["hit"]
        group_rows[name] = st

    feature_rows = []
    feat_map: Dict[str, List[Dict[str, Any]]] = {}
    for s in samples:
        for f in s["features"]:
            feat_map.setdefault(f, []).append(s)
    for f, sub in feat_map.items():
        st = _stats(sub)
        feature_rows.append({
            "feature": f, "n": st["n"], "hit": st["hit"],
            "avg_ret": st["avg_ret"], "gain_pp": st["hit"] - base["hit"],
        })
    feature_rows.sort(key=lambda r: r["gain_pp"])
    return {
        "horizon": horizon,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "n": base["n"],
        "base_hit": base["hit"],
        "base_avg_ret": base["avg_ret"],
        "groups": group_rows,
        "features": feature_rows,
    }


def render_md(report: Dict[str, Any]) -> str:
    lines = [
        "# 5m 粒度追涨类规则验证（intraday_eval_samples 台账）",
        "",
        f"- 生成时间：{report['generated_at']}；horizon={report['horizon']} 根K线",
        f"- 样本：{report['n']:,} 条分钟级预测观测；基线命中率 {report['base_hit']:.1f}%、平均收益 {report['base_avg_ret']:.3f}%",
        "- 口径：特征归一化（剥离参数/分值）后按追涨类（放量上攻/滞涨、VWAP高偏离、RSI超买、高位十字星、大阳线、情绪高潮）与风险类对照统计",
        "",
        "| 分组 | 样本 | 命中率 | 平均收益 | 相对基线增益 |",
        "|---|---|---|---|---|",
    ]
    for name, st in report["groups"].items():
        lines.append(
            f"| {name} | {int(st['n']):,} | {st['hit']:.1f}% | {st['avg_ret']:+.3f}% | {st['gain_pp']:+.1f}pp |"
        )
    lines += ["", "### 特征级明细（按增益升序，n≥100）", "",
              "| 特征 | 样本 | 命中率 | 平均收益 | 增益 |", "|---|---|---|---|---|"]
    for r in report["features"]:
        if r["n"] < 100:
            continue
        lines.append(
            f"| {r['feature']} | {r['n']:,} | {r['hit']:.1f}% | {r['avg_ret']:+.3f}% | {r['gain_pp']:+.1f}pp |"
        )
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--horizon", type=int, default=5)
    ap.add_argument("--codes", default="")
    ap.add_argument("--write", default=None)
    args = ap.parse_args()
    samples = load_samples(args.horizon, [c.strip() for c in args.codes.split(",") if c.strip()] or None)
    if not samples:
        print("无可用样本")
        return 0
    report = build_report(samples, args.horizon)
    md = render_md(report)
    print(md)
    if args.write:
        out = Path(args.write)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md, encoding="utf-8")
        print(f"\n已写入: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
