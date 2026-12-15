#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""交易决策辅助回测：覆盖常见标的类型，walk-forward 核对 T+2 情景预测。

用法：
    python scripts/backtest_trading_decision.py
    python scripts/backtest_trading_decision.py --codes 600519,300750 --max-windows 40
    python scripts/backtest_trading_decision.py --mode long --horizon 10

设计原则（诚实优先，绝不美化）：
1. 每个 cutoff 只用「截至该日」的历史预测 T+2，再与真实 T+2 四价核对，无未来函数；
2. 方向命中率必须与「恒定看涨」「恒定看跌」基线对比——不优于基线就明确标注
   「无稳定方向优势」，此时决策辅助理应 abstain / 降级；
3. 输出收盘 MAPE、区间覆盖率、盈/亏情景的实现比例，全部是样本实测值，不虚构准确率；
4. 本脚本只读历史数据，不修改任何生产数据。

回测结果写入 stdout JSON（可选 --out 落盘），不自动更新任何评分或建议。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# 常见标的类型样本：主板大盘/主板银行/创业板/科创板/ETF/指数
DEFAULT_CODES = ["600519", "000001", "300750", "688981", "159915", "SH000001"]


def _mean(values: Sequence[float]) -> Optional[float]:
    clean = [v for v in values if v is not None]
    return round(sum(clean) / len(clean), 4) if clean else None


def _load_rows(code: str, days: int):
    from api.v1.endpoints.dashboard import _df_to_rows
    from api.v1.endpoints.kline import _fetch_daily_bars

    frame, source = _fetch_daily_bars(code, days)
    return _df_to_rows(frame), source


def _window_predict(rows: List[Dict[str, Any]], cutoff: int, code: str, mode: str, horizon: int):
    """用 rows[:cutoff] 预测，返回 (assist, 真实T+2价)。"""
    from src.services.trading_decision_assist import build_decision_assist

    history = rows[:cutoff]
    if len(history) < 30:
        return None, None
    assist = build_decision_assist(history, code, mode, horizon=horizon)
    # 目标：T+1 后一日（index cutoff+1）就是 T+2 真实价（cutoff 是最后历史日 index cutoff-1）
    target_idx = cutoff + 1 if mode == "short" else cutoff + horizon - 1
    if target_idx >= len(rows):
        return assist, None
    actual = rows[target_idx]
    return assist, actual


def backtest_code(
    code: str,
    *,
    mode: str = "short",
    horizon: int = 10,
    max_windows: int = 40,
    stride: int = 3,
    lookback: int = 260,
) -> Dict[str, Any]:
    rows, source = _load_rows(code, lookback + 30)
    if len(rows) < 60:
        return {"code": code, "available": False, "reason": f"历史不足（{len(rows)} 根）"}

    from src.services.trading_decision_assist import verify_assist

    start = 40
    end = len(rows) - (2 if mode == "short" else horizon) - 1
    cutoffs = list(range(start, max(start + 1, end + 1), max(1, stride)))
    if max_windows > 0:
        cutoffs = cutoffs[-max_windows:]

    dir_hits: List[float] = []
    always_up: List[float] = []
    always_down: List[float] = []
    range_cover: List[float] = []
    close_abs_dev: List[float] = []
    actionable_count = 0
    verified = 0

    for cutoff in cutoffs:
        assist, actual = _window_predict(rows, cutoff, code, mode, horizon)
        if assist is None or not assist.get("available") or not actual:
            continue
        result = verify_assist(assist, actual)
        if not result.get("available"):
            continue
        verified += 1
        actual_chg = result.get("actual_change_pct")
        pred_chg = assist.get("close_change_pct")
        if actual_chg is not None and pred_chg is not None:
            hit = 1.0 if result.get("direction_hit") else 0.0
            dir_hits.append(hit)
            always_up.append(1.0 if actual_chg > 0 else 0.0)
            always_down.append(1.0 if actual_chg < 0 else 0.0)
        range_cover.append(1.0 if result.get("range_covers_close") else 0.0)
        fields = result.get("fields") or {}
        if "close" in fields:
            close_abs_dev.append(abs(fields["close"]["dev_pct"]))
        if assist.get("actionable"):
            actionable_count += 1

    hit_rate = _mean(dir_hits)
    base_up = _mean(always_up)
    base_down = _mean(always_down)
    better_than_baseline = bool(
        hit_rate is not None
        and hit_rate > max(base_up or 0.0, base_down or 0.0) + 0.02
    )

    return {
        "code": code,
        "available": True,
        "source": source,
        "mode": mode,
        "horizon": horizon if mode == "long" else 2,
        "windows": len(cutoffs),
        "verified": verified,
        "actionable_rate": round(actionable_count / verified, 4) if verified else None,
        "direction_hit_rate": hit_rate,
        "baseline_always_up": base_up,
        "baseline_always_down": base_down,
        "has_stable_direction_edge": better_than_baseline,
        "range_coverage_rate": _mean(range_cover),
        "close_mape_pct": _mean(close_abs_dev),
        "verdict": (
            "有稳定方向优势（样本内，仍需样本外复核）" if better_than_baseline
            else "无稳定方向优势：决策辅助应保持 abstain / 降级为数据参考"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codes", default=",".join(DEFAULT_CODES), help="逗号分隔的标的清单")
    parser.add_argument("--mode", choices=["short", "long"], default="short")
    parser.add_argument("--horizon", type=int, default=10)
    parser.add_argument("--max-windows", type=int, default=40)
    parser.add_argument("--stride", type=int, default=3)
    parser.add_argument("--lookback", type=int, default=260)
    parser.add_argument("--out", default="", help="可选：结果落盘 JSON 路径")
    args = parser.parse_args()

    codes = [c.strip().upper() for c in args.codes.split(",") if c.strip()]
    results = [
        backtest_code(
            code, mode=args.mode, horizon=args.horizon,
            max_windows=args.max_windows, stride=args.stride, lookback=args.lookback,
        )
        for code in codes
    ]

    available = [r for r in results if r.get("available")]
    summary = {
        "generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "mode": args.mode,
        "codes": codes,
        "tested": len(available),
        "avg_direction_hit_rate": _mean([r["direction_hit_rate"] for r in available if r.get("direction_hit_rate") is not None]),
        "avg_range_coverage": _mean([r["range_coverage_rate"] for r in available if r.get("range_coverage_rate") is not None]),
        "avg_close_mape_pct": _mean([r["close_mape_pct"] for r in available if r.get("close_mape_pct") is not None]),
        "codes_with_direction_edge": [r["code"] for r in available if r.get("has_stable_direction_edge")],
        "note": "方向命中率对比恒定看涨/看跌基线；未超基线即判定无稳定方向优势。MAPE/覆盖率为样本实测，不构成收益承诺。",
        "results": results,
    }
    payload = json.dumps(summary, ensure_ascii=False, indent=2, default=str)
    print(payload)
    if args.out:
        Path(args.out).write_text(payload, encoding="utf-8")
    return 0 if available else 1


if __name__ == "__main__":
    raise SystemExit(main())
