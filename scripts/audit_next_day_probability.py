# -*- coding: utf-8 -*-
"""次日「收涨概率」的口径核对与判别力审计（逐日 + 分层 + 基准率对照）。

为什么需要它
    2026-10-07 曾以「1 日回测 r≈-0.02」为由把次日上涨概率从对外表述下线。事后核对发现
    根因不是「模型没本事」，而是**低层口径坏了**：引擎/确定性档（线上绝大多数行）不传
    采样样本，旧实现把 ``prob_up`` 硬编码成 50%，再经小样本平滑，输出**恒为 50%**——
    一个常数当然与实际上涨零相关。修复后（``next_day_prob_up_source=model-band``）
    概率按 ``Φ(预测涨跌幅 / 单日 σ)`` 计算，并被写入台账（``prob_up`` /
    ``prob_source`` / ``prob_sigma_pct``），本脚本负责逐日复核它到底有没有判别力。

口径
    目标事件：目标交易日 **收盘价 > 锚点日收盘价**（与 ``next_day_prob_up`` 同义）。
    基准率：该目标日「全部已核对记录里收涨的比例」——逐日市场方向差异极大，
    任何概率都必须先跑赢这个基准率，才有资格进入打分或对外展示。
    指标：Brier 分数（越小越好）与相对基准率的技巧分（>0 才算有增量信息）、
    可靠性分桶（预测概率 vs 实际收涨率）。

用法::

    python scripts/audit_next_day_probability.py                 # 全部已核对记录
    python scripts/audit_next_day_probability.py --tier engine   # 只看某个来源层级
    python scripts/audit_next_day_probability.py --days 30
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path
from typing import Dict, List, Optional

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

DEFAULT_LEDGER = REPO / "data" / "kronos_next_day_ledger.db"


def load_rows(db_path: Path, *, tier: Optional[str] = None, days: Optional[int] = None) -> List[Dict]:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(next_day_forecasts)")}
        if "prob_up" not in cols:
            print("台账还没有 prob_up 列（未升级或尚未写入）——先让预测链路跑一轮再审计。")
            return []
        sql = ("SELECT stock_code, target_date, engine_tier, anchor_close, actual_close, "
               "prob_up, prob_source, prob_sigma_pct, prob_market_prior, confidence, consensus_score "
               "FROM next_day_forecasts WHERE actual_close IS NOT NULL AND anchor_close IS NOT NULL")
        params: List = []
        if days:
            sql += " AND target_date >= date('now', ?)"
            params.append("-%d day" % int(days))
        if tier:
            sql += " AND engine_tier = ?"
            params.append(tier)
        rows = [dict(r) for r in conn.execute(sql, params)]
    finally:
        conn.close()

    out = []
    for r in rows:
        if r.get("prob_up") is None:
            continue
        anchor = float(r["anchor_close"])
        if anchor <= 0:
            continue
        out.append({
            "code": r["stock_code"],
            "target": str(r["target_date"])[:10],
            "tier": r.get("engine_tier") or "",
            "p": float(r["prob_up"]) / 100.0,
            "source": r.get("prob_source") or "(未标注)",
            "sigma_pct": r.get("prob_sigma_pct"),
            "prior": (float(r["prob_market_prior"]) / 100.0
                      if r.get("prob_market_prior") is not None else None),
            "confidence": r.get("confidence"),
            "consensus": r.get("consensus_score"),
            "y": 1.0 if float(r["actual_close"]) > anchor else 0.0,
        })
    return out


def brier(rows: List[Dict], key: str = "p") -> float:
    return sum((r[key] - r["y"]) ** 2 for r in rows) / len(rows) if rows else float("nan")


def main() -> int:
    parser = argparse.ArgumentParser(description="次日收涨概率的口径与判别力审计")
    parser.add_argument("--ledger", default=str(DEFAULT_LEDGER))
    parser.add_argument("--tier", default="")
    parser.add_argument("--days", type=int, default=0)
    args = parser.parse_args()

    db_path = Path(args.ledger)
    if not db_path.is_file():
        print("台账不存在：%s" % db_path)
        return 2
    rows = load_rows(db_path, tier=args.tier or None, days=args.days or None)
    if not rows:
        return 1

    print("样本 %d 条；口径分布 %s" % (
        len(rows), {s: sum(1 for r in rows if r["source"] == s) for s in {r["source"] for r in rows}}))
    print("")

    print("== 总体判别力（目标事件：目标日收盘 > 锚点日收盘）==")
    rate = sum(r["y"] for r in rows) / len(rows)
    print("  实际收涨比例（基准率）= %.3f" % rate)
    print("  Brier：记录概率 %.4f | 恒 50%% %.4f | 恒基准率 %.4f"
          % (brier(rows), sum((0.5 - r["y"]) ** 2 for r in rows) / len(rows),
             sum((rate - r["y"]) ** 2 for r in rows) / len(rows)))
    base_b = sum((rate - r["y"]) ** 2 for r in rows) / len(rows)
    print("  相对「恒基准率」的技巧分 = %+.3f（>0 才说明概率带来增量信息）"
          % (1 - brier(rows) / base_b if base_b else float("nan")))
    print("")

    print("== 逐日（市场方向差异极大，必须逐日看）==")
    print("%-12s %8s %8s %10s %8s %8s %10s" % ("目标日", "n", "基准率", "概率均值", "Brier", "基准Brier", "技巧分"))
    days = sorted({r["target"] for r in rows})
    for day in days:
        sub = [r for r in rows if r["target"] == day]
        if len(sub) < 10:
            continue
        rate_d = sum(r["y"] for r in sub) / len(sub)
        base_d = sum((rate_d - r["y"]) ** 2 for r in sub) / len(sub)
        b = brier(sub)
        print("%-12s %6d %8.3f %8.3f %8.4f %8.4f %+10.3f"
              % (day, len(sub), rate_d, sum(r["p"] for r in sub) / len(sub), b, base_d,
                 1 - b / base_d if base_d else float("nan")))
    print("")

    print("== 可靠性（全样本，按记录概率分桶）==")
    print("%-14s %6s %10s %10s %8s" % ("概率区间", "n", "预测均值", "实际收涨率", "偏差"))
    for lo, hi in ((0.0, 0.35), (0.35, 0.45), (0.45, 0.55), (0.55, 0.65), (0.65, 1.01)):
        sub = [r for r in rows if lo <= r["p"] < hi]
        if not sub:
            continue
        pm = sum(r["p"] for r in sub) / len(sub)
        ym = sum(r["y"] for r in sub) / len(sub)
        print("%-14s %6d %10.3f %10.3f %+8.3f"
              % ("[%.2f,%.2f)" % (lo, hi), len(sub), pm, ym, ym - pm))
    print("")
    print("== 逐日可靠性（同上，但分日期列出，避免被某一天的行情平均掉）==")
    for day in days:
        sub = [r for r in rows if r["target"] == day]
        if len(sub) < 50:
            continue
        print("  %s：" % day, end="")
        for lo, hi in ((0.0, 0.35), (0.35, 0.55), (0.55, 1.01)):
            m = [r for r in sub if lo <= r["p"] < hi]
            if not m:
                continue
            print(" [%.2f,%.2f) 预测%.2f/实际%.2f(n=%d)"
                  % (lo, hi, sum(r["p"] for r in m) / len(m), sum(r["y"] for r in m) / len(m), len(m)),
                  end="")
        print("")
    print("")
    print("判读：逐日技巧分都为负 = 该概率当前仍不如「当天直接押基准率」。此时正确的用法是")
    print("      ——概率只做留痕与降级（权重 0），不要进入打分或对外交易表述；")
    print("      等它逐日跑赢基准率后，再用 NEXT_DAY_PROB_SCORE_WEIGHT 打开权重。")

    with_prior = [r for r in rows if r.get("prior") is not None]
    if with_prior:
        from src.services.quant.prob_calibration import combine_with_market_prior

        print("")
        print("== 市场条件概率 vs 单股口径（同一批记录，逐日对照）==")
        print("   口径：p_cond = sigmoid(logit(市场先验) + logit(p_stock))，仅在对账时离线计算；")
        print("   是否启用由 NEXT_DAY_PROB_MARKET_CONDITIONAL 控制，启用前必须先看本表。")
        print("%-12s %6s %8s %10s %10s %10s" % ("目标日", "n", "基准率", "单股Brier", "条件Brier", "先验均值"))
        for day in days:
            sub = [r for r in with_prior if r["target"] == day]
            if len(sub) < 10:
                continue
            rate_d = sum(r["y"] for r in sub) / len(sub)
            base_d = sum((rate_d - r["y"]) ** 2 for r in sub) / len(sub)
            b_stock = brier(sub)
            cond = [combine_with_market_prior(r["p"], r["prior"]) for r in sub]
            b_cond = sum((p - r["y"]) ** 2 for p, r in zip(cond, sub, strict=False)) / len(sub)
            print("%-12s %6d %8.3f %10.4f %10.4f %10.3f  单股技巧%+.3f 条件技巧%+.3f"
                  % (day, len(sub), rate_d, b_stock, b_cond,
                     sum(r["prior"] for r in sub) / len(sub),
                     1 - b_stock / base_d if base_d else float("nan"),
                     1 - b_cond / base_d if base_d else float("nan")))
        better = sum(1 for day in days
                     if len([r for r in with_prior if r["target"] == day]) >= 10
                     and sum((combine_with_market_prior(r["p"], r["prior"]) - r["y"]) ** 2
                             for r in with_prior if r["target"] == day)
                     < sum((r["p"] - r["y"]) ** 2 for r in with_prior if r["target"] == day))
        print("")
        print("  市场条件口径更优的日数：%d / %d（≥ 全部有样本日数的一半且逐日技巧分转正，"
              "才考虑打开 NEXT_DAY_PROB_MARKET_CONDITIONAL）"
              % (better, len([d for d in days
                              if len([r for r in with_prior if r["target"] == d]) >= 10])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
