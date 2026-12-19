# -*- coding: utf-8 -*-
"""跑一轮「因子榜 → 影子权重 → 真实收益 A/B → 证据充分度裁决」闭环（默认 dry-run）。

这是把因子挖掘能力接进系统循环的周期入口：
1. 从本地只读日线库取一批股票的 OHLCV 面板；
2. 用 ``factor_miner.mine_factors`` 评估因子全集、产出榜单（含训练/验证切分防过拟合）；
3. 用 ``factor_shadow_ab.shadow_report`` 从榜单数据驱动生成影子权重，并用真实前瞻收益
   与生产权重做 A/B 裁决；
4. 用 ``factor_shadow_gate.evaluate_evidence`` 结合历史账本判断证据是否充分到值得人工复核。

默认**纯 dry-run**：不写任何账本、不碰生产权重、不改决策信号、不注册路由。
显式 ``--record`` 才把本轮结果追加到独立旁路账本 ``factor_shadow_ab.jsonl``（幂等、可删即回滚）。

红线：不 import save_weights、不写 strength_weights.json、不改 score/action、不加 API 路由。
与已有 ``validate_shadow_on_returns.py``（验证人工影子权重）平行但独立：
本脚本验证的是「因子榜数据驱动生成的影子权重」，写自己的账本，互不污染。

用法::

    python scripts/run_factor_shadow_ab.py                         # 只读演练
    python scripts/run_factor_shadow_ab.py --record                # 演练并记录账本
    python scripts/run_factor_shadow_ab.py --start 2026-06-01 --split 2026-09-01 --limit-codes 30
    python scripts/run_factor_shadow_ab.py --codes 600519,000001,300750
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_DB = ROOT / "data" / "stock_analysis.db"
DEFAULT_CODES = (
    "000555,000858,002594,300006,300265,600519,000001,600036,002027,601318,"
    "000002,300750,600030,002415,000651,601899,600900,002230,300059,601012"
)
# 每只股票作为样本锚点的最少日线数：需 >=30 才能算四维分，且要留出前瞻窗口。
MIN_BARS = 36


def _load_panels(db_path: Path, start: str, codes: list[str], limit: int) -> dict[str, pd.DataFrame]:
    """只读取日线面板；返回 {code: DataFrame(index=date, 列含 open/high/low/close/volume/amount)}。"""
    if not db_path.exists():
        raise FileNotFoundError(f"日线库不存在: {db_path}")
    placeholders = ",".join("?" for _ in codes)
    sql = (
        "SELECT code,date,open,high,low,close,volume,amount FROM stock_daily "
        f"WHERE date >= ? AND code IN ({placeholders}) ORDER BY code,date"
    )
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        df = pd.read_sql_query(sql, con, params=[start, *codes])
    finally:
        con.close()
    panels: dict[str, pd.DataFrame] = {}
    for code, group in df.groupby("code"):
        group = group.sort_values("date")
        if len(group) < MIN_BARS:
            continue
        panels[str(code)] = group.set_index("date")[
            ["open", "high", "low", "close", "volume", "amount"]
        ]
        if limit > 0 and len(panels) >= limit:
            break
    return panels


def _mine_panels(panels: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """factor_miner 需要 vol 列（内部按 Alpha101 口径命名），做一次只读列名映射。"""
    return {
        code: frame.rename(columns={"volume": "vol"})
        for code, frame in panels.items()
    }


def _build_samples(panels: dict[str, pd.DataFrame], horizon: int, step: int) -> list[dict]:
    """用 strength.dimension_scores 逐日算四维分 + 前瞻收益，构造真实 A/B 样本。"""
    from src.quant_lab.strength import dimension_scores

    samples: list[dict] = []
    for frame in panels.values():
        close = frame["close"]
        for i in range(30, len(frame) - horizon, step):
            scores = dimension_scores(frame.iloc[: i + 1])
            if not scores.get("available"):
                continue
            base = float(close.iloc[i])
            if base <= 0:
                continue
            fwd = (float(close.iloc[i + horizon]) / base - 1.0) * 100.0
            if pd.notna(fwd):
                samples.append({"scores": scores["dimensions"], "next_return_pct": fwd})
    return samples


def main() -> int:
    parser = argparse.ArgumentParser(description="因子榜影子权重 A/B 闭环（默认 dry-run）")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="只读日线库路径")
    parser.add_argument("--start", default="2026-06-01", help="取数起始交易日")
    parser.add_argument("--split", default="", help="因子评估训练/验证切分日（空=不切分）")
    parser.add_argument("--codes", default="", help="股票代码逗号分隔；空=用默认池")
    parser.add_argument("--limit-codes", type=int, default=0, help="最多取几只股票，0=不限")
    parser.add_argument("--periods", default="1,5", help="前瞻周期逗号分隔")
    parser.add_argument("--horizon", type=int, default=5, help="真实样本前瞻收益天数")
    parser.add_argument("--step", type=int, default=2, help="样本锚点步长（1=逐日）")
    parser.add_argument("--top-k", type=int, default=20, help="进入影子权重生成的榜单条数")
    parser.add_argument("--record", action="store_true", help="实际写旁路账本；不带则仅演练")
    args = parser.parse_args()

    from src.quant_lab.factor_miner import mine_factors, top_factors
    from src.quant_lab.factor_shadow_ab import FactorShadowLedger, shadow_report
    from src.quant_lab.factor_shadow_gate import evaluate_evidence

    codes = [c.strip() for c in args.codes.split(",") if c.strip()] if args.codes else DEFAULT_CODES.split(",")
    periods = tuple(int(p) for p in args.periods.split(",") if p.strip())
    panels = _load_panels(Path(args.db), args.start, codes, args.limit_codes)
    if not panels:
        print(json.dumps({"error": "无可用日线面板（检查 --start/--codes/--db）"}, ensure_ascii=False))
        return 0

    # STEP 1 因子榜
    report = mine_factors(
        _mine_panels(panels), periods=periods, min_cross_section=10, split_date=args.split
    )
    board = top_factors(report, top_k=args.top_k, usable_only=False)

    # STEP 2 真实四维分 + 前瞻收益样本
    samples = _build_samples(panels, args.horizon, args.step)
    if not samples:
        print(json.dumps({"error": "无有效样本（日线不足或四维分不可用）"}, ensure_ascii=False))
        return 0

    # STEP 3 影子权重 + 真实收益 A/B
    out = shadow_report(board, samples)

    # STEP 4 证据充分度裁决（结合历史账本）
    ledger = FactorShadowLedger()
    history = ledger.list_records(limit=100)
    decision = evaluate_evidence(history + [out])

    saved = None
    if args.record:
        saved = ledger.record(out, dry_run=False)

    summary = {
        "dry_run": not args.record,
        "weights_written": False,
        "production_weights_untouched": True,
        "readonly": True,
        "data": {
            "codes": len(panels),
            "factors_evaluated": report.factors_evaluated,
            "ranked": report.summary()["ranked"],
            "usable": report.summary()["usable"],
            "split_date": args.split,
            "samples": len(samples),
        },
        "proposal": {
            "verdict": out["proposal"]["verdict"],
            "coverage": out["proposal"]["coverage"],
            "evidence_ic": {k: v["ic"] for k, v in out["proposal"]["evidence"].items()},
            "production_weights": out["proposal"]["production_weights"],
            "shadow_weights": out["proposal"]["shadow_weights"],
            "no_change": out["proposal"]["no_change"],
        },
        "ab": out["comparison"]["validate"],
        "evidence_gate": decision.to_dict(),
        "ledger_recorded": bool(saved and saved.get("appended")),
        "ledger_summary": ledger.summary(),
        "note": "影子权重仅作对照，不生效；escalate_ready 仅建议人工复核，不构成生效。",
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
