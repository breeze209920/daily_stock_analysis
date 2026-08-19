#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
历史画像引擎 vs 规则基线 A/B 验证 + 融合参数离线搜索（阶段二门槛）
=================================================================

同一批 walk-forward 评估点，双 arm 对比：
  - arm R（规则基线）：IntradayQuantEngine 规则分，无历史融合
  - arm B（生产路径）：规则分 + 个股历史K线画像融合（±10 有界调整）

每个点记录历史证据（n / prob_up / avg_return），除当前融合口径外，
离线模拟多种变体（证据强度门槛 / 最大调整幅度 / 符号一致性），
一次数据拉取即可回答「融合参数往哪个方向调、能否达到 +3pp 门槛」。

用法：
  python scripts/ab_history_vs_rules.py                  # 默认取 INTRADAY_EVAL_CODES / 默认 horizon
  python scripts/ab_history_vs_rules.py --horizons 5
  python scripts/ab_history_vs_rules.py --codes 600519,300750 --out /tmp/ab.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import setup_env  # noqa: E402

setup_env()

from src.services.intraday_verification_service import IntradayVerificationService  # noqa: E402
from src.services.quant.intraday_quant_engine import IntradayQuantEngine  # noqa: E402
from src.services.quant.stock_history_pattern_engine import StockHistoryPatternEngine  # noqa: E402

DEFAULT_OUT = ROOT / "data" / "ab_history_vs_rules.json"
GATE_PP = 3.0  # 阶段二门槛：方向命中提升 >= +3pp

VARIANTS = [
    {"name": "current", "gap": None, "max_delta": None, "sign_consistency": False},
    {"name": "gap_0.12", "gap": 0.12, "max_delta": None, "sign_consistency": False},
    {"name": "gap_0.20", "gap": 0.20, "max_delta": None, "sign_consistency": False},
    {"name": "max_delta_20", "gap": None, "max_delta": 20.0, "sign_consistency": False},
    {"name": "gap_0.12_max_delta_20", "gap": 0.12, "max_delta": 20.0, "sign_consistency": False},
    {"name": "sign_consistency", "gap": None, "max_delta": None, "sign_consistency": True},
    {"name": "gap_0.12_sign_consistency", "gap": 0.12, "max_delta": None, "sign_consistency": True},
]


def _direction(bias: str) -> int:
    return 1 if bias == "看涨" else -1 if bias == "看跌" else 0


def _hit(direction: int, ret: float) -> Optional[bool]:
    if direction == 0:
        return None
    return (ret > 0) if direction == 1 else (ret < 0)


def _score_direction(score: float) -> int:
    return 1 if score >= 55 else -1 if score <= 45 else 0


def aggregate_ab(points: List[Dict[str, Any]]) -> Dict[str, Any]:
    """对双 arm 逐点结果做汇总（纯函数，便于单测）。"""
    def arm_stats(key: str) -> Dict[str, Any]:
        n = h = 0
        ret_sum = 0.0
        for p in points:
            d = p[key]
            if d == 0:
                continue
            n += 1
            if _hit(d, p["ret"]):
                h += 1
            ret_sum += p["ret"]
        return {
            "n": n,
            "hit_rate": round(h / n, 4) if n else None,
            "avg_return": round(ret_sum / n, 4) if n else None,
        }

    paired = [p for p in points if p["r_dir"] != 0 and p["b_dir"] != 0]
    paired_r_hit = sum(1 for p in paired if _hit(p["r_dir"], p["ret"]))
    paired_b_hit = sum(1 for p in paired if _hit(p["b_dir"], p["ret"]))
    paired_r_rate = paired_r_hit / len(paired) if paired else None
    paired_b_rate = paired_b_hit / len(paired) if paired else None

    switches = [p for p in paired if p["r_dir"] != p["b_dir"]]
    activated = [p for p in points if p["r_dir"] == 0 and p["b_dir"] != 0]
    deactivated = [p for p in points if p["r_dir"] != 0 and p["b_dir"] == 0]

    delta_pp = None
    passed = None
    if paired_r_rate is not None and paired_b_rate is not None:
        delta_pp = round((paired_b_rate - paired_r_rate) * 100.0, 2)
        passed = delta_pp >= GATE_PP

    return {
        "overall_rules": arm_stats("r_dir"),
        "overall_blended": arm_stats("b_dir"),
        "paired": {
            "n": len(paired),
            "rules_hit_rate": round(paired_r_rate, 4) if paired_r_rate is not None else None,
            "blended_hit_rate": round(paired_b_rate, 4) if paired_b_rate is not None else None,
            "delta_pp": delta_pp,
        },
        "switches": {
            "n": len(switches),
            "rules_hit_rate": round(
                sum(1 for p in switches if _hit(p["r_dir"], p["ret"])) / len(switches), 4)
            if switches else None,
            "blended_hit_rate": round(
                sum(1 for p in switches if _hit(p["b_dir"], p["ret"])) / len(switches), 4)
            if switches else None,
        },
        "boundary": {
            "activated_n": len(activated),
            "activated_blended_hit_rate": round(
                sum(1 for p in activated if _hit(p["b_dir"], p["ret"])) / len(activated), 4)
            if activated else None,
            "deactivated_n": len(deactivated),
        },
        "gate": {
            "criterion": f"paired_blended_hit_rate - paired_rules_hit_rate >= +{GATE_PP:.0f}pp",
            "delta_pp": delta_pp,
            "passed": passed,
        },
    }


def _blended_direction(rule_score: float, ev: Dict[str, Any], engine: StockHistoryPatternEngine,
                       gap: Optional[float], max_delta: Optional[float],
                       sign_consistency: bool) -> Dict[str, Any]:
    """对单点证据计算融合后的分与方向（含参数变体模拟，不依赖真实 blend 调用）。"""
    if not ev.get("ok") or ev.get("fallback", True):
        return {"score": rule_score, "dir": _score_direction(rule_score), "applied": False, "delta": 0.0}
    n = int(ev.get("n", 0))
    prob_up = float(ev.get("prob_up", 0.5))
    gap_v = engine.evidence_weak_gap if gap is None else gap
    max_delta_v = engine.max_score_delta if max_delta is None else max_delta
    if n < engine.min_samples or abs(prob_up - 0.5) < gap_v:
        return {"score": rule_score, "dir": _score_direction(rule_score), "applied": False, "delta": 0.0}
    if sign_consistency:
        avg_ret = float(ev.get("avg_return", 0.0) or 0.0)
        if (prob_up - 0.5) * avg_ret <= 0:
            return {"score": rule_score, "dir": _score_direction(rule_score), "applied": False, "delta": 0.0}
    sample_ramp = min(1.0, n / engine.min_samples)
    strength = (prob_up - 0.5) * 2.0
    delta = float(max(-max_delta_v, min(max_delta_v, strength * max_delta_v * sample_ramp)))
    score = float(max(0.0, min(100.0, rule_score + delta)))
    return {"score": round(score, 1), "dir": _score_direction(score), "applied": True, "delta": round(delta, 2)}


def _paired_replay(df, horizon: int, svc_r: IntradayVerificationService,
                   history_engine: StockHistoryPatternEngine,
                   horizon_engine: IntradayQuantEngine) -> List[Dict[str, Any]]:
    points: List[Dict[str, Any]] = []
    if df is None or df.empty or len(df) < svc_r.warmup + horizon + 2:
        return points
    total = len(df)
    first = svc_r.warmup
    last = total - horizon - 1
    if last <= first:
        return points
    count = last - first + 1
    stride = max(1, count // svc_r.max_eval_points)
    for idx in range(first, last + 1, stride):
        prefix = df.iloc[: idx + 1]
        r = svc_r._predict(prefix, horizon)
        if not r.get("ok"):
            continue
        ret = svc_r._forward_return(df, idx, horizon)
        if ret is None:
            continue
        r_score = float(r.get("score", 50.0))
        ev = history_engine.query(prefix, horizon=horizon)
        cur = _blended_direction(r_score, ev, history_engine, None, None, False)
        points.append({
            "ts": idx,
            "r_dir": _direction(str(r.get("bias", "中性"))),
            "b_dir": cur["dir"],
            "ret": float(ret),
            "r_score": r_score,
            "b_score": cur["score"],
            "applied": cur["applied"],
            "delta": cur["delta"],
            "ev": {
                "n": int(ev.get("n", 0)),
                "prob_up": ev.get("prob_up"),
                "avg_return": ev.get("avg_return"),
                "ok": bool(ev.get("ok", False)),
                "fallback": bool(ev.get("fallback", True)),
            },
        })
    return points


def _fetch_daily_df(code: str, days: int) -> Any:
    """日线数据：优先本地 DuckDB 数据仓（快、稳），缺失/过期回退 DataFetcherManager。"""
    try:
        import duckdb
        import pandas as pd

        con = duckdb.connect(str(ROOT / "data" / "warehouse.duckdb"), read_only=True)
        try:
            df = con.execute("""
                SELECT trade_date AS date, open, high, low, close, volume,
                       amount, pct_chg, turnover_rate AS turnover
                FROM daily_bars
                WHERE code = ?
                ORDER BY trade_date
            """, [code]).df()
        finally:
            con.close()
        if df is not None and not df.empty:
            df["date"] = pd.to_datetime(df["date"])
            df = df.tail(days).reset_index(drop=True)
            return df
    except Exception as exc:  # noqa: BLE001 - 本地仓不可用回退网络
        print(f"  {code} 数据仓读取失败，回退网络: {exc}")
    from data_provider.base import DataFetcherManager
    try:
        df, _source = DataFetcherManager().get_daily_data(code, days=days)
        return df
    except Exception as exc:  # noqa: BLE001
        print(f"  {code} 日线网络获取失败: {exc}")
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description="历史画像 vs 规则 A/B 验证 + 融合参数离线搜索")
    parser.add_argument("--horizons", default="", help="逗号分隔，默认取验证服务 DEFAULT_HORIZONS")
    parser.add_argument("--codes", default="", help="逗号分隔，默认取 INTRADAY_EVAL_CODES")
    parser.add_argument("--days", type=int, default=None, help="分钟数据回溯天数（默认取 env）")
    parser.add_argument("--granularity", choices=["minute", "daily"], default="minute",
                        help="回放粒度：minute（5m，默认）| daily（日线，horizon=3）")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="JSON 输出路径")
    args = parser.parse_args()

    granularity = args.granularity
    if args.horizons:
        horizons = [int(h) for h in args.horizons.split(",") if h.strip()]
    else:
        horizons = [3] if granularity == "daily" else list(IntradayVerificationService().horizons)
    codes = [c.strip() for c in args.codes.split(",") if c.strip()] or None

    svc_r = IntradayVerificationService(use_history=False)
    history_engine = StockHistoryPatternEngine()
    horizon_engine = IntradayQuantEngine()
    pool = svc_r._resolve_codes(codes)

    report: Dict[str, Any] = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "codes": [p["code"] for p in pool],
        "granularity": granularity,
        "kline_interval": svc_r.kline_interval if granularity == "minute" else "daily",
        "gate": None,
        "variants": {},
        "by_horizon": {},
    }
    print(f"A/B 双 arm 回放：{len(pool)} 只 × horizon {horizons}（granularity={granularity}）")

    all_points: Dict[int, List[Dict[str, Any]]] = {h: [] for h in horizons}
    for item in pool:
        code = item["code"]
        df = (svc_r._fetch_minute_df(code) if granularity == "minute"
              else _fetch_daily_df(code, args.days or 130))
        if df is None or df.empty:
            print(f"  {code} 数据不可用，跳过")
            continue
        for horizon in horizons:
            all_points[horizon].extend(_paired_replay(df, horizon, svc_r, history_engine, horizon_engine))
        print(f"  {code} 完成（{len(df)} 根K线）")

    def run_variant(name: str, gap, max_delta, sign_consistency) -> Dict[str, Any]:
        pts = []
        for p in all_points.values():
            for pt in p:
                b = _blended_direction(pt["r_score"], pt["ev"], history_engine, gap, max_delta,
                                       sign_consistency)
                pts.append({**pt, "b_dir": b["dir"], "b_score": b["score"]})
        agg = aggregate_ab(pts)
        return {
            "name": name,
            **agg,
            "applied_n": sum(1 for p in pts if p["b_score"] != p["r_score"]),
        }

    for horizon in horizons:
        pts = all_points[horizon]
        res = aggregate_ab(pts)
        report["by_horizon"][str(horizon)] = res
        print(f"\n[horizon={horizon}] 配对样本 n={res['paired']['n']} | "
              f"rules={res['paired']['rules_hit_rate']:.1%} blended={res['paired']['blended_hit_rate']:.1%} "
              f"Δ={res['paired']['delta_pp']:+.2f}pp" if res["paired"]["n"] else
              f"\n[horizon={horizon}] 无配对样本")

    # 当前融合口径（与验证服务/执行服务一致）
    current_pts = []
    for pts in all_points.values():
        for pt in pts:
            b = _blended_direction(pt["r_score"], pt["ev"], history_engine, None, None, False)
            current_pts.append({**pt, "b_dir": b["dir"], "b_score": b["score"]})
    report["overall"] = aggregate_ab(current_pts)
    report["gate"] = report["overall"]["gate"]
    applied_n = sum(1 for p in current_pts if p["applied"])

    print("\n===== 阶段二门槛判定（当前融合口径，配对方向命中） =====")
    print(f"rules  整体方向命中: {report['overall']['overall_rules']['hit_rate']:.1%} (n={report['overall']['overall_rules']['n']})")
    print(f"blended整体方向命中: {report['overall']['overall_blended']['hit_rate']:.1%} (n={report['overall']['overall_blended']['n']})")
    g = report["gate"]
    if g["delta_pp"] is not None:
        print(f"配对 Δ={g['delta_pp']:+.2f}pp（门槛 +{GATE_PP:.0f}pp）→ {'✅ 达标' if g['passed'] else '❌ 未达标'}")
    else:
        print("配对样本不足，无法判定")
    print(f"融合应用 n={applied_n} | 方向翻转 n={report['overall']['switches']['n']} | "
          f"激活 n={report['overall']['boundary']['activated_n']}（命中 {report['overall']['boundary']['activated_blended_hit_rate']}）")

    print("\n===== 融合参数离线搜索（同一份数据，仅改变融合口径） =====")
    for v in VARIANTS:
        res = run_variant(v["name"], v["gap"], v["max_delta"], v["sign_consistency"])
        report["variants"][v["name"]] = res
        p = res["paired"]
        print(f"  {v['name']:<26} applied_n={res['applied_n']:<5} 翻转={res['switches']['n']:<4} "
              f"激活={res['boundary']['activated_n']:<4} 配对Δ={p['delta_pp'] if p['delta_pp'] is not None else 'N/A':>7} → "
              f"{'✅' if res['gate']['passed'] else '—'}")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n机器可读输出: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
