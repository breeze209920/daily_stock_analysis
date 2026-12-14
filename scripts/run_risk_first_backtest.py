# -*- coding: utf-8 -*-
"""运行「风险优先」组合回测，输出可复核的 JSON + Markdown 报告。

用法：
    python scripts/run_risk_first_backtest.py
    python scripts/run_risk_first_backtest.py --bars-dir data/quant_lab/bars --out-dir reports/risk_first
    python scripts/run_risk_first_backtest.py --start-date 2025-01-01

报告默认写入 ``reports/risk_first/``；不联网、不访问数据库、不修改线上状态。
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.quant_lab.data import BarsError, load_bars
from src.quant_lab.portfolio_backtest import run_portfolio_backtest
from src.quant_lab.risk_gate import RiskConfig
from src.quant_lab.symbol_baselines import baseline_report, estimate_baseline, per_symbol_thresholds


def _load_frames(bars_dir: Path) -> Dict[str, Any]:
    files = sorted(list(bars_dir.glob("*.csv")) + list(bars_dir.glob("*.json")))
    if not files:
        raise BarsError(f"目录下没有日线文件: {bars_dir}")
    frames: Dict[str, Any] = {}
    for path in files:
        try:
            frames[path.stem] = load_bars(path)
        except BarsError as exc:
            print(f"[risk-first] 跳过 {path.name}: {exc}", file=sys.stderr)
    if not frames:
        raise BarsError("没有可用的日线，回测中止")
    return frames


def _markdown(payload: Dict[str, Any]) -> str:
    result = payload["result"]
    capital = result["capital"]
    risk = result["risk"]
    weekly = result["weekly"]
    trading = result["trading"]
    target = result["target_evaluation"]
    lines: List[str] = [
        "# 风险优先交易系统回测报告",
        "",
        f"- 生成时间：{payload['generated_at']}",
        f"- 样本：{', '.join(result['codes'])}（{result['period']['trading_days']} 个交易日，"
        f"{result['period']['start']} → {result['period']['end']}）",
        "- 成交口径：T 日收盘出信号，T+1 开盘成交；含佣金、印花税、双边滑点与涨跌停过滤；"
        "日内止损/止盈按保守顺序成交。",
        "",
        "## 核心结果",
        "",
        "| 指标 | 数值 | 约束 |",
        "| --- | ---: | --- |",
        f"| 总收益 | {capital['total_return_pct']}% | 周 10% 目标：观测项，非承诺 |",
        f"| 年化收益 | {capital['cagr_pct']}% | — |",
        f"| 最大回撤 | {risk['max_drawdown_pct']}% | ≤ {risk['max_drawdown_limit_pct']}% |",
        f"| 夏普比率 | {risk['sharpe_ratio']} | — |",
        f"| 周胜率 | {weekly['win_rate_pct']}% | — |",
        f"| 最好/最差周 | {weekly['best_pct']}% / {weekly['worst_pct']}% | — |",
        f"| 最长连败周 | {weekly['longest_losing_streak']} | — |",
        f"| 达标周数 | {weekly['weeks_meeting_target']}/{weekly['count']} | 目标 {weekly['target_pct']}%/周 |",
        f"| 交易笔数 / 胜率 | {trading['trade_count']} / {trading['win_rate_pct']}% | — |",
        f"| 平均持仓 | {trading['avg_holding_days']} 日 | — |",
        f"| 信号延迟 | {result['signal_latency_days']} 个交易日 | 收盘→次开盘 |",
        "",
        "## 目标判定（如实披露）",
        "",
        f"- 周度目标全部达标：{'是' if target['weekly_target_met'] else '否'}",
        f"- 最大回撤在安全线内：{'是' if target['drawdown_within_limit'] else '否'}",
        f"- {target['honest_note']}",
        f"- {target['interpretation']}",
        "",
        "## 门禁拒绝分布（Top 10）",
        "",
        "| 原因 | 次数 |",
        "| --- | ---: |",
    ]
    for reason, count in list(result["rejections"].items())[:10]:
        lines.append(f"| {reason} | {count} |")
    lines.extend(["", "## 最近 12 周收益", "", "| 周 | 区间 | 收益 |", "| --- | --- | ---: |"])
    for item in result["weekly_returns"][-12:]:
        lines.append(f"| {item['week']} | {item['start_date']} → {item['end_date']} | {item['return_pct']}% |")
    lines.extend([
        "",
        "## 个股 HLC 基准（最新一根日线）",
        "",
        "| 代码 | ATR% | ATR% p20/p80 | 止损 | 止盈 | 强度门槛 | 收盘位置上限 |",
        "| --- | ---: | --- | ---: | ---: | ---: | ---: |",
    ])
    for code, item in payload["baselines"].items():
        base = item["baseline"]
        th = item["thresholds"]
        lines.append(
            f"| {code} | {base['atr_pct']:.2f} | {base['atr_pct_p20']:.2f}/{base['atr_pct_p80']:.2f} "
            f"| {th['stop_pct']}% | {th['take_profit_pct']}% | {th['min_strength_score']} "
            f"| {th['max_close_position']} |"
        )
    lines.extend([
        "",
        "## 复现",
        "",
        "```bash",
        "python scripts/run_risk_first_backtest.py",
        "python -m pytest tests/test_quant_lab_risk_first.py -q",
        "```",
        "",
    ])
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    repo_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="风险优先交易系统回测")
    parser.add_argument("--bars-dir", default=str(repo_root / "data" / "quant_lab" / "bars"))
    parser.add_argument("--out-dir", default=str(repo_root / "reports" / "risk_first"))
    parser.add_argument("--start-date", default=None)
    parser.add_argument("--end-date", default=None)
    args = parser.parse_args(argv)

    bars_dir = Path(args.bars_dir).expanduser()
    out_dir = Path(args.out_dir).expanduser()
    try:
        frames = _load_frames(bars_dir)
    except BarsError as exc:
        print(f"[risk-first] {exc}", file=sys.stderr)
        return 2

    cfg = RiskConfig()
    result = run_portfolio_backtest(
        frames, cfg=cfg, start_date=args.start_date, end_date=args.end_date)
    baselines = {}
    for code, frame in frames.items():
        baseline = estimate_baseline(frame, code)
        baselines[code] = baseline_report(baseline, per_symbol_thresholds(baseline))

    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "method": "risk-first-portfolio-v1",
        "config": asdict(cfg),
        "pipeline": result["pipeline"],
        "baselines": baselines,
        "result": {key: value for key, value in result.items()
                   if key not in ("equity_curve", "trades", "orders")},
        "detail_counts": {
            "equity_points": len(result["equity_curve"]),
            "trades": len(result["trades"]),
            "orders": len(result["orders"]),
        },
    }
    payload["result"]["weekly_returns"] = result["weekly_returns"]

    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "risk_first_report.json"
    md_path = out_dir / "risk_first_report.md"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                         encoding="utf-8")
    md_path.write_text(_markdown(payload), encoding="utf-8")

    capital = result["capital"]
    risk = result["risk"]
    weekly = result["weekly"]
    print(f"[risk-first] {result['period']['start']} → {result['period']['end']} "
          f"({result['period']['trading_days']} 交易日 / {len(frames)} 标的)")
    print(f"  配置: 横截面TOP={result.get('cross_section_config', {}).get('top_n') if result.get('cross_section_config') else 'off'}  "
          f"离场={result.get('exit_mode')}  追踪ATR倍数={result.get('trail_atr_mult')}")
    print(f"  总收益 {capital['total_return_pct']}%  年化 {capital['cagr_pct']}%  "
          f"最大回撤 {risk['max_drawdown_pct']}%")
    print(f"  周胜率 {weekly['win_rate_pct']}%  达标周 {weekly['weeks_meeting_target']}/{weekly['count']}  "
          f"最长连败周 {weekly['longest_losing_streak']}")
    print(f"  成交 {result['trading']['trade_count']} 笔  信号延迟 {result['signal_latency_days']} 日")
    print(f"  报告: {json_path}")
    print(f"  报告: {md_path}")
    if not result["target_evaluation"]["weekly_target_met"]:
        print("  结论: 周 10% 目标未达成；报告如实披露，未通过剔除亏损周或未来函数美化。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
