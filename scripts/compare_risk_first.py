# -*- coding: utf-8 -*-
"""同一份日线上对比风险链路打磨前后的表现，并做 TOP N 参数敏感性检查。

用法：
    python scripts/compare_risk_first.py

只做离线回测对比，不修改线上状态，不联网。所有配置共用同一份日线与同一套门禁。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.quant_lab.cross_section import CrossSectionConfig
from src.quant_lab.data import BarsError, load_bars
from src.quant_lab.portfolio_backtest import run_portfolio_backtest
from src.quant_lab.risk_gate import RiskConfig

SCENARIOS: List[Dict[str, Any]] = [
    {"name": "baseline_原版", "use_cross_section": False, "exit_mode": "hard", "top_n": None},
    {"name": "cross_only_TOP2", "use_cross_section": True, "exit_mode": "hard", "top_n": 2},
    {"name": "trend_only_原选股", "use_cross_section": False, "exit_mode": "trend_extend", "top_n": None},
    {"name": "polished_TOP2", "use_cross_section": True, "exit_mode": "trend_extend", "top_n": 2},
    {"name": "sensitivity_TOP1", "use_cross_section": True, "exit_mode": "trend_extend", "top_n": 1},
    {"name": "sensitivity_TOP3", "use_cross_section": True, "exit_mode": "trend_extend", "top_n": 3},
    # 1.5×ATR 追踪在实测中偏紧；单列一组 3.0×ATR，检验是参数问题还是逻辑问题。
    {"name": "policed_wide_trail_3ATR", "use_cross_section": True,
     "exit_mode": "trend_extend", "top_n": 2, "trail_atr_mult": 3.0},
]


def main(argv: Optional[List[str]] = None) -> int:
    bars_dir = REPO_ROOT / "data" / "quant_lab" / "bars"
    out_dir = REPO_ROOT / "reports" / "risk_first"
    frames = {}
    for path in sorted(bars_dir.glob("*.csv")):
        try:
            frames[path.stem] = load_bars(path)
        except BarsError as exc:
            print(f"[compare] 跳过 {path.name}: {exc}", file=sys.stderr)
    if not frames:
        print("[compare] 没有可用日线", file=sys.stderr)
        return 2

    rows: List[Dict[str, Any]] = []
    raw_results: Dict[str, Any] = {}
    for scenario in SCENARIOS:
        name = scenario["name"]
        top_n = scenario.get("top_n")
        cs_cfg = CrossSectionConfig(top_n=top_n) if top_n else CrossSectionConfig()
        print(f"[compare] 正在跑 {name} ...", flush=True)
        result = run_portfolio_backtest(
            frames,
            cfg=RiskConfig(),
            cross_section_cfg=cs_cfg,
            use_cross_section=bool(scenario["use_cross_section"]),
            exit_mode=str(scenario["exit_mode"]),
            trail_atr_mult=float(scenario.get("trail_atr_mult", 1.5)),
        )
        raw_results[name] = {
            key: value for key, value in result.items()
            if key not in ("equity_curve", "trades", "orders")
        }
        capital = result["capital"]
        risk = result["risk"]
        weekly = result["weekly"]
        trading = result["trading"]
        rows.append({
            "scenario": name,
            "top_n": top_n,
            "exit_mode": result["exit_mode"],
            "total_return_pct": capital["total_return_pct"],
            "cagr_pct": capital["cagr_pct"],
            "max_drawdown_pct": risk["max_drawdown_pct"],
            "sharpe": risk["sharpe_ratio"],
            "exposure_pct": risk["exposure_pct"],
            "weekly_win_pct": weekly["win_rate_pct"],
            "best_week_pct": weekly["best_pct"],
            "worst_week_pct": weekly["worst_pct"],
            "weeks_meeting_target": weekly["weeks_meeting_target"],
            "week_count": weekly["count"],
            "longest_losing_weeks": weekly["longest_losing_streak"],
            "trades": trading["trade_count"],
            "trade_win_pct": trading["win_rate_pct"],
            "avg_r": trading["avg_r_multiple"],
            "avg_holding_days": trading["avg_holding_days"],
        })
        print(f"  {name}: 收益 {capital['total_return_pct']}%  回撤 {risk['max_drawdown_pct']}%  "
              f"平均R {trading['avg_r_multiple']}  交易 {trading['trade_count']}", flush=True)

    header = ("scenario", "total_return_pct", "max_drawdown_pct", "sharpe",
              "weeks_meeting_target", "avg_r", "trades", "avg_holding_days")
    lines = [
        "# 风险优先链路打磨对比",
        "",
        f"- 生成时间：{datetime.now().isoformat(timespec='seconds')}",
        "- 样本与成本口径与 `risk_first_report.md` 完全一致；仅改变横截面选股与离场模式。",
        "",
        "| " + " | ".join(header) + " |",
        "| " + " | ".join("---" for _ in header) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(str(row[key]) for key in header) + " |")
    lines.extend([
        "",
        "## 判定口径",
        "",
        "- 改进只在「回撤不超过 baseline + 1 个百分点」且「平均 R 提升」时算有效；",
        "- TOP N=1/2/3 同时改善才算稳定，否则视为单参数过拟合，不采用；",
        "- 周 10% 目标仍是观测项，不因打磨而改成承诺。",
        "",
    ])
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "polish_comparison.json"
    md_path = out_dir / "polish_comparison.md"
    json_path.write_text(json.dumps(
        {"generated_at": datetime.now().isoformat(timespec="seconds"),
         "scenarios": rows, "raw": raw_results},
        ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    md_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"[compare] 报告: {json_path}")
    print(f"[compare] 报告: {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
