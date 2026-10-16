# -*- coding: utf-8 -*-
"""次日大盘概率的核对与校准依据（逐日 + 三分类 Brier + 先验有效性）。

为什么需要它
    个股的「市场条件概率」要拿大盘预报的 ``direction.probabilities`` 当先验，而实测该先验
    极端且没有历史记录（当天给出上涨概率 4.3%）。本脚本读大盘留存台账
    （``src/services/market_forecast_ledger.py``，由预报服务在生成时自动留存、目标日收盘后
    自动回填等权全市场真实结果），回答三个问题：

      1. 大盘方向判对了吗？（三分类命中率）
      2. 给出的概率比「直接押基准率」好吗？（Brier 与技巧分）
      3. 它能不能当作个股先验？—— 即 **先验上涨概率 vs 真实上涨家数占比** 的关系
         （这是个股条件概率真正需要的那一步，比指数涨跌更贴近用途）。

用法::

    python scripts/audit_market_probability.py
    python scripts/audit_market_probability.py --days 90
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from src.services import market_forecast_ledger as mfl  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="次日大盘概率的核对与校准依据")
    parser.add_argument("--days", type=int, default=90)
    args = parser.parse_args()

    rows = mfl.list_recent(days=args.days, limit=500)
    if not rows:
        print("台账暂无记录（大盘预报服务尚未在生成时留存）。")
        return 1

    verified = [r for r in rows if r.get("actual_label")]
    print("留存 %d 条；已核对 %d 条；待核对 %d 条" % (len(rows), len(verified), len(rows) - len(verified)))
    print("")
    print("== 逐日：预测 vs 真实（等权全市场）==")
    print("%-12s %-6s %7s %7s %7s %7s %9s %9s %9s"
          % ("目标日", "预测", "up%", "flat%", "down%", "真实", "等权涨跌%", "上涨家数比", "样本数"))
    for r in sorted(rows, key=lambda x: str(x["target_trade_date"])):
        print("%-12s %-6s %7s %7s %7s %-6s %9s %9s %9s" % (
            str(r["target_trade_date"])[:10],
            (r.get("label") or "-")[:6],
            "%.1f" % (100 * (r.get("prob_up") or 0)),
            "%.1f" % (100 * (r.get("prob_flat") or 0)),
            "%.1f" % (100 * (r.get("prob_down") or 0)),
            (r.get("actual_label") or "待核对")[:6],
            ("%+.2f" % r["actual_avg_pct"]) if r.get("actual_avg_pct") is not None else "-",
            ("%.3f" % r["actual_up_ratio"]) if r.get("actual_up_ratio") is not None else "-",
            r.get("actual_stock_count") or "-",
        ))

    summary = mfl.stats(days=args.days)
    print("")
    print("== 汇总（已核对 %d 天）==" % summary.get("verified", 0))
    if summary.get("verified"):
        print("  方向命中率 %.1f%%（三分类：等权涨跌 > ±0.3%% 记 up/down，其余 flat）"
              % summary["direction_hit_rate_pct"])
        print("  概率 Brier %.4f | 恒基准率 %.4f | 相对技巧分 %s"
              % (summary["brier"], summary["base_brier"], summary["brier_skill_vs_base"]))
        print("  预测 up 概率均值 %.3f vs 真实上涨家数占比均值 %.3f（差 %+.3f）"
              % (summary["prior_up_mean"], summary["up_ratio_mean"],
                 summary["prior_up_mean"] - summary["up_ratio_mean"]))
        print("  真实三分类分布 %s" % summary["actual_counts"])

    if verified:
        n = len(verified)
        # 先验是否「极端」：up 概率 <10% 但真实上涨家数过半 之类
        extreme = [r for r in verified
                   if (r.get("prob_up") or 0) < 0.10 and (r.get("actual_up_ratio") or 0) > 0.5]
        print("")
        print("== 先验可用性检查 ==")
        print("  「预测 up<10%% 而真实上涨家数>50%%」的日子：%d / %d" % (len(extreme), n))
        if n >= 5:
            xs = [float(r.get("actual_up_ratio") or 0.0) for r in verified]
            ys = [float(r.get("prob_up") or 0.0) for r in verified]
            mx, my = sum(xs) / n, sum(ys) / n
            cov = sum((a - mx) * (b - my) for a, b in zip(xs, ys, strict=False))
            sx = (sum((a - mx) ** 2 for a in xs)) ** 0.5
            sy = (sum((b - my) ** 2 for b in ys)) ** 0.5
            corr = cov / (sx * sy) if sx and sy else float("nan")
            print("  corr(预测 up 概率, 真实上涨家数占比) = %+.3f（>0 才具备当个股先验的资格）" % corr)
        else:
            print("  样本 <5 天，暂不计算相关性（先积累）")
        print("")
        print("判读：先验要么完成自身校准（同 prob_calibration 的 isotonic/Platt 套路），")
        print("      要么在个股条件概率里保持关闭（NEXT_DAY_PROB_MARKET_CONDITIONAL=0），")
        print("      直到「多数交易日 Brier 更低 + 与真实上涨家数正相关」同时成立。")
    else:
        print("")
        print("尚无已核对记录：目标日收盘后由预报服务自动回填（等权全市场真实结果）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
