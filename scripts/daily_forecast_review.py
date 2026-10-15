# -*- coding: utf-8 -*-
"""次日预测链路的每日自动审计：跑齐三份证据、给出开关裁定、落一份当天报告。

为什么要有它
    本仓库在预测链路上两次犯同一个错：**用印象代替留痕**。
      · 2026-10-07 以「上涨概率与实际上涨零相关」下掉展示——真实原因是该字段在引擎档
        恒为 50%，一个常数当然零相关；
      · 2026-10-15 要用大盘概率当个股先验时，发现它没有任何历史记录，「准不准」无从判断。
    所以把「跑证据 + 判据 + 留痕」固化成每天一次的任务：人只看裁定与理由。

它做什么（按顺序，每步 fail-open，一步失败不影响其余）
    1. 四价幅度校准复核      scripts/tune_next_day_calibration.py
    2. 个股收涨概率审计      scripts/audit_next_day_probability.py
    3. 大盘先验审计          scripts/audit_market_probability.py
    4. 汇总三份证据 → 三条开关的裁定（开/不开/继续观察）+ 当天报告落盘

裁定规则（写死在代码里，避免每天口径漂移）
    · NEXT_DAY_PROB_MARKET_CONDITIONAL：已核对大盘样本 ≥5 天
      且「先验 up 概率 vs 真实上涨家数占比」相关 > 0
      且条件口径在 ≥60% 的交易日 Brier 更低。
    · NEXT_DAY_PROB_SCORE_WEIGHT：个股概率逐日技巧分 > 0 的交易日 ≥60%（且样本 ≥5 天）。
    · 四价高/低收缩系数：双向切分验证仍为负（即样本外仍改善）→ 保持；否则提示回退。

用法::

    python scripts/daily_forecast_review.py                # 跑一次并落报告
    python scripts/daily_forecast_review.py --days 30      # 指定回看窗口
    python scripts/daily_forecast_review.py --no-write     # 只看裁定，不落盘
"""

from __future__ import annotations

import argparse
import io
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Tuple

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

REPORT_DIR = REPO / ".claude" / "reviews" / "daily"


def _run(script: str, *args: str, timeout: int = 1800) -> Tuple[int, str]:
    """跑一个审计脚本并回收输出（用同一个解释器，保证与仓库环境一致）。"""
    cmd = [sys.executable, str(REPO / "scripts" / script), *args]
    try:
        proc = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except Exception as exc:  # noqa: BLE001 - 单步失败不影响整体审计
        return 1, "[%s 执行失败] %s" % (script, exc)


def _parse_calibration(out: str) -> Dict[str, object]:
    """从调优脚本输出里取「四字段平均 MAPE: a -> b (-x%)」与双向切分结论。"""
    result: Dict[str, object] = {}
    m = re.search(r"四字段平均 MAPE:\s*([\d.]+)%\s*->\s*([\d.]+)%\s*\(([+-][\d.]+)%\)", out)
    if m:
        result["mape_before"] = float(m.group(1))
        result["mape_after"] = float(m.group(2))
        result["mape_delta_pct"] = float(m.group(3))
    outs: Dict[str, List[float]] = {}
    missing: List[str] = []
    for field in ("high", "low"):
        # 数值列可能是 nan（该段样本不足），必须显式识别——否则会「静默少一个字段」，
        # 而这正是本审计要防的病（用印象代替留痕）。
        row = re.search(
            r"^%s\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)" % field, out, re.M)
        if row:
            try:
                pair = [float(row.group(4).rstrip("%")), float(row.group(5).rstrip("%"))]
                outs[field] = pair
                if any(v != v for v in pair):     # nan = 该段样本不足，显式记一笔
                    missing.append(field)
            except ValueError:
                missing.append(field)
        else:
            missing.append(field)
    result["split"] = outs
    result["split_missing"] = missing
    return result


def _parse_probability(out: str) -> Dict[str, object]:
    """从概率审计输出里取逐日技巧分与「条件口径更优日数」。"""
    result: Dict[str, object] = {}
    days_skill: List[float] = []
    for m in re.finditer(r"^(\d{4}-\d{2}-\d{2})\s+\d+\s+[\d.]+\s+[\d.]+\s+[\d.]+\s+[\d.]+\s+([+-][\d.]+)",
                         out, re.M):
        days_skill.append(float(m.group(2)))
    result["days_skill"] = days_skill
    result["days"] = len(days_skill)
    result["skill_positive_days"] = sum(1 for v in days_skill if v > 0)
    m = re.search(r"市场条件口径更优的日数：(\d+)\s*/\s*(\d+)", out)
    if m:
        result["cond_better"] = int(m.group(1))
        result["cond_total"] = int(m.group(2))
    return result


def _parse_market(out: str) -> Dict[str, object]:
    """从大盘审计输出里取样本数、技巧分与「先验 vs 真实上涨家数」相关。"""
    result: Dict[str, object] = {}
    m = re.search(r"已核对\s*(\d+)\s*条", out)
    if m:
        result["verified"] = int(m.group(1))
    m = re.search(r"概率 Brier\s*([\d.]+)\s*\|\s*恒基准率\s*([\d.]+)\s*\|\s*相对技巧分\s*([-\d.None]+)", out)
    if m:
        result["brier"] = float(m.group(1))
        result["base_brier"] = float(m.group(2))
    m = re.search(r"corr\(预测 up 概率, 真实上涨家数占比\)\s*=\s*([+-][\d.]+)", out)
    if m:
        result["prior_corr"] = float(m.group(1))
    m = re.search(r"「预测 up<10% 而真实上涨家数>50%」的日子：(\d+)\s*/\s*(\d+)", out)
    if m:
        result["extreme_days"] = int(m.group(1))
        result["extreme_total"] = int(m.group(2))
    return result


def _verdicts(cal: Dict[str, object], prob: Dict[str, object],
              mkt: Dict[str, object]) -> List[Tuple[str, str, str]]:
    """返回 [(开关/参数, 裁定, 理由)]。裁定只有三种：打开 / 保持 / 回退。"""
    out: List[Tuple[str, str, str]] = []

    days = int(prob.get("days") or 0)
    pos = int(prob.get("skill_positive_days") or 0)
    if days >= 5 and pos >= 0.6 * days:
        out.append(("NEXT_DAY_PROB_SCORE_WEIGHT", "打开",
                    "个股概率逐日技巧分为正 %d/%d 天" % (pos, days)))
    else:
        out.append(("NEXT_DAY_PROB_SCORE_WEIGHT", "保持 0",
                    "个股概率逐日技巧分为正 %d/%d 天（需 ≥5 天且 ≥60%%）" % (pos, days)))

    verified = int(mkt.get("verified") or 0)
    corr = mkt.get("prior_corr")
    cond_better, cond_total = int(prob.get("cond_better") or 0), int(prob.get("cond_total") or 0)
    if (verified >= 5 and corr is not None and float(corr) > 0
            and cond_total >= 5 and cond_better >= 0.6 * cond_total):
        out.append(("NEXT_DAY_PROB_MARKET_CONDITIONAL", "打开",
                    "先验与真实上涨家数相关 %+.3f、条件口径更优 %d/%d 天"
                    % (float(corr), cond_better, cond_total)))
    elif verified < 5:
        out.append(("NEXT_DAY_PROB_MARKET_CONDITIONAL", "继续观察",
                    "大盘先验仅核对 %d 天（需 ≥5 天）" % verified))
    else:
        out.append(("NEXT_DAY_PROB_MARKET_CONDITIONAL", "保持关闭",
                    "先验相关 %s、条件口径更优 %d/%d 天，未同时达标"
                    % (("无" if corr is None else "%+.3f" % float(corr)), cond_better, cond_total)))

    split = cal.get("split") or {}
    bad = [f for f, pair in split.items() if max(pair) > 0]
    missing = cal.get("split_missing") or []
    if not split:
        out.append(("四价高/低收缩系数", "继续观察", "样本不足，未能做双向切分验证"))
    elif bad:
        out.append(("四价高/低收缩系数", "回退待复核",
                    "%s 的样本外切分不再改善（%s），建议复核系数" % (", ".join(bad), split)))
    else:
        out.append(("四价高/低收缩系数", "保持",
                    "双向切分仍为负（样本外仍改善）：%s%s"
                    % (split, "；未解析字段 %s（样本不足）" % ",".join(missing) if missing else "")))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="次日预测链路每日自动审计")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args()

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    sections: List[Tuple[str, str]] = []

    # 调优脚本的口径是「按来源层级 + 按日切分」，没有 --days 参数
    rc1, out1 = _run("tune_next_day_calibration.py", "--tier", "engine")
    sections.append(("四价幅度校准复核（tune_next_day_calibration.py）", out1))

    rc2, out2 = _run("audit_next_day_probability.py", "--days", str(args.days))
    sections.append(("个股收涨概率审计（audit_next_day_probability.py）", out2))

    rc3, out3 = _run("audit_market_probability.py", "--days", str(args.days))
    sections.append(("大盘先验审计（audit_market_probability.py）", out3))

    cal = _parse_calibration(out1)
    prob = _parse_probability(out2)
    mkt = _parse_market(out3)
    verdicts = _verdicts(cal, prob, mkt)

    buf = io.StringIO()
    buf.write("# 次日预测链路 · 每日审计 %s\n\n" % stamp)
    buf.write("命令：`python scripts/daily_forecast_review.py --days %d`\n\n" % args.days)
    buf.write("## 今日裁定\n\n")
    buf.write("| 开关 / 参数 | 裁定 | 依据 |\n| --- | --- | --- |\n")
    for name, decision, reason in verdicts:
        buf.write("| `%s` | **%s** | %s |\n" % (name, decision, reason))
    buf.write("\n## 关键数字\n\n")
    buf.write("- 四价校准：%s\n" % (
        "四字段平均 MAPE %.3f%% → %.3f%%（%+.1f%%）"
        % (cal.get("mape_before", float("nan")), cal.get("mape_after", float("nan")),
           cal.get("mape_delta_pct", float("nan"))) if cal.get("mape_after") else "样本不足"))
    buf.write("- 个股概率：已核对 %s 天，逐日技巧分为正 %s 天\n"
              % (prob.get("days", 0), prob.get("skill_positive_days", 0)))
    buf.write("- 大盘先验：已核对 %s 天，Brier %s（基准 %s），先验-真实相关 %s\n"
              % (mkt.get("verified", 0), mkt.get("brier", "-"), mkt.get("base_brier", "-"),
                 mkt.get("prior_corr", "-")))
    buf.write("\n## 原始输出\n\n")
    for title, text in sections:
        buf.write("### %s\n\n```\n%s\n```\n\n" % (title, text.strip()[:20000]))
    report = buf.getvalue()

    print(report.split("## 原始输出")[0])
    print("退出码：四价 %d / 个股 %d / 大盘 %d" % (rc1, rc2, rc3))

    if not args.no_write:
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        path = REPORT_DIR / ("%s.md" % datetime.now().strftime("%Y%m%d"))
        path.write_text(report, encoding="utf-8")
        print("报告已写入：%s" % path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
