# -*- coding: utf-8 -*-
"""多时段决定性裁决：一次性回答「影子权重是否值得推进生产」。

与 ``run_factor_shadow_ab.py``（每周攒一条周报）互补：周报看的是单时点噪声，
本脚本把真实收益样本按日期切成 K 个**不重叠时间窗**，每段独立做 A/B，得到
多条真正独立的证据，一次性喂给 ``factor_shadow_gate.evaluate_evidence``。

目的不是攒证据，而是做一次**决定性裁决**：
- 若影子权重在多个时段方向一致地占优且幅度够大 → 够资格提交人工治理评审；
- 若方向摇摆 / 幅度始终在噪声内 → 明确 no-go，避免用"再等等"无限拖延；
- 若样本/记录不足 → watch，继续积累。

默认**纯只读**：不写账本、不碰生产权重、不改决策信号、不注册路由。
显式 ``--record`` 才把裁决摘要追加到独立旁路账本 ``factor_shadow_verdict.jsonl``
（append-only、被 .gitignore 覆盖、可删即回滚）。

红线：不 import save_weights、不写 strength_weights.json、不改 score/action、
不加 API 路由。影子权重永不自行生效，GO/NO-GO 仅为治理建议。

用法::

    python scripts/run_factor_shadow_verdict.py                       # 只读裁决
    python scripts/run_factor_shadow_verdict.py --windows 4           # 切4个时段
    python scripts/run_factor_shadow_verdict.py --record              # 记录裁决摘要
    python scripts/run_factor_shadow_verdict.py --start 2026-06-01 --split 2026-09-01
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Sequence

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_DB = ROOT / "data" / "stock_analysis.db"
DEFAULT_LEDGER = ROOT / "data" / "quant_lab" / "factor_shadow_verdict.jsonl"
DEFAULT_CODES = (
    "000555,000858,002594,300006,300265,600519,000001,600036,002027,601318,"
    "000002,300750,600030,002415,000651,601899,600900,002230,300059,601012"
)
MIN_BARS = 36


def _load_panels(db_path: Path, start: str, codes: List[str], limit: int) -> Dict[str, pd.DataFrame]:
    """只读取日线面板；返回 {code: DataFrame(index=date, OHLCVA)}。"""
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
    panels: Dict[str, pd.DataFrame] = {}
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


def _build_dated_samples(
    panels: Mapping[str, pd.DataFrame], horizon: int, step: int
) -> List[Dict[str, Any]]:
    """构造带日期的真实四维分 + 前瞻收益样本，并按日期升序排序。

    关键：必须按日期排序后再切窗，否则按 code 分组遍历会让时间窗日期乱序，
    切出的"段"是样本索引块而非真正的不重叠时间窗。
    """
    from src.quant_lab.strength import dimension_scores

    dated: List[Dict[str, Any]] = []
    for code, frame in panels.items():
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
                dated.append(
                    {
                        "date": str(frame.index[i]),
                        "scores": scores["dimensions"],
                        "next_return_pct": float(fwd),
                    }
                )
    dated.sort(key=lambda x: x["date"])
    return dated


def _split_windows(
    dated: Sequence[Mapping[str, Any]], n_windows: int
) -> List[List[Mapping[str, Any]]]:
    """按日期排序后的样本切成 K 个尽量均匀、不重叠的连续时间窗。"""
    n = len(dated)
    k = max(1, min(int(n_windows), n))
    base, rem = divmod(n, k)
    windows: List[List[Mapping[str, Any]]] = []
    cursor = 0
    for idx in range(k):
        size = base + (1 if idx < rem else 0)
        if size <= 0:
            continue
        windows.append(list(dated[cursor : cursor + size]))
        cursor += size
    return windows


def _governance_verdict(decision: Mapping[str, Any]) -> str:
    """把证据门结论翻译成治理建议三档。

    - go    : escalate_ready，方向一致且幅度够大，够资格人工评审；
    - watch : insufficient/样本不足，证据还没攒够，继续观察；
    - no-go : tie / favor_production，明确无优势或反向，不推进生产。
    """
    level = str(decision.get("level") or "")
    if level == "escalate_ready":
        return "go"
    if level in {"tie", "favor_production"}:
        return "no-go"
    return "watch"  # insufficient / favor_shadow（未达 escalate）等


def run_verdict(
    panels: Mapping[str, pd.DataFrame],
    *,
    windows: int,
    periods: Sequence[int],
    split_date: str,
    top_k: int,
    horizon: int,
    step: int,
) -> Dict[str, Any]:
    """纯计算：多时段决定性裁决，零 I/O、零生产改动。"""
    from src.quant_lab.factor_miner import mine_factors, top_factors
    from src.quant_lab.factor_shadow_ab import ab_compare, shadow_report
    from src.quant_lab.factor_shadow_gate import evaluate_evidence

    mine_panels = {
        code: frame.rename(columns={"volume": "vol"}) for code, frame in panels.items()
    }
    report = mine_factors(
        mine_panels, periods=tuple(periods), min_cross_section=10, split_date=split_date
    )
    board = top_factors(report, top_k=top_k, usable_only=False)

    dated = _build_dated_samples(panels, horizon, step)
    if not dated:
        return {"error": "无有效样本", "governance_verdict": "watch"}

    plain = [
        {"scores": s["scores"], "next_return_pct": s["next_return_pct"]} for s in dated
    ]
    out = shadow_report(board, plain)
    shadow_w = out["proposal"]["shadow_weights"]
    prod_w = out["proposal"]["production_weights"]

    win_samples = _split_windows(dated, windows)
    records: List[Dict[str, Any]] = []
    window_summaries: List[Dict[str, Any]] = []
    for idx, chunk in enumerate(win_samples):
        if not chunk:
            continue
        chunk_plain = [
            {"scores": s["scores"], "next_return_pct": s["next_return_pct"]} for s in chunk
        ]
        ab = ab_compare(shadow_w, prod_w, chunk_plain)
        validate = ab["validate"]
        records.append({"comparison": {"validate": validate}})
        window_summaries.append(
            {
                "window": idx + 1,
                "date_from": str(chunk[0]["date"]),
                "date_to": str(chunk[-1]["date"]),
                "samples": validate.get("samples_valid"),
                "ic_delta": validate.get("ic_delta"),
                "verdict": validate.get("verdict"),
            }
        )

    decision = evaluate_evidence(records)
    gov = _governance_verdict(decision.to_dict())
    return {
        "governance_verdict": gov,
        "weights_written": False,
        "production_weights_untouched": True,
        "readonly": True,
        "data": {
            "codes": len(panels),
            "factors_evaluated": report.factors_evaluated,
            "ranked": report.summary()["ranked"],
            "usable": report.summary()["usable"],
            "samples": len(dated),
            "windows": len(window_summaries),
            "split_date": split_date,
        },
        "proposal": {
            "production_weights": prod_w,
            "shadow_weights": shadow_w,
            "coverage": out["proposal"].get("coverage"),
            "no_change": out["proposal"].get("no_change"),
        },
        "windows": window_summaries,
        "evidence_gate": decision.to_dict(),
        "note": (
            "GOVERNANCE_VERDICT 仅为治理建议；影子权重永不自行生效，"
            "是否推进受控灰度须人工决策。"
        ),
    }


def _append_ledger(ledger_path: Path, result: Mapping[str, Any]) -> bool:
    """把裁决摘要 append 到独立账本；按 identity 幂等。返回是否新增。"""
    identity = "{}|{}|{}".format(
        result.get("governance_verdict"),
        result.get("data", {}).get("samples"),
        result.get("evidence_gate", {}).get("level"),
    )
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    existing: List[str] = []
    if ledger_path.exists():
        existing = ledger_path.read_text(encoding="utf-8").splitlines()
    for line in existing:
        if not line.strip():
            continue
        try:
            if json.loads(line).get("identity") == identity:
                return False
        except (ValueError, TypeError):
            continue
    payload = {
        "identity": identity,
        "recorded_at": pd.Timestamp.now("UTC").isoformat(),
        "governance_verdict": result.get("governance_verdict"),
        "windows": result.get("windows"),
        "evidence_gate": {
            "level": result.get("evidence_gate", {}).get("level"),
            "metrics": result.get("evidence_gate", {}).get("metrics"),
        },
        "weights_written": False,
        "production_weights_untouched": True,
    }
    with ledger_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="多时段决定性裁决（默认只读）")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="只读日线库路径")
    parser.add_argument("--start", default="2026-06-01", help="取数起始交易日")
    parser.add_argument("--split", default="2026-09-01", help="因子评估训练/验证切分日")
    parser.add_argument("--codes", default="", help="股票代码逗号分隔；空=用默认池")
    parser.add_argument("--limit-codes", type=int, default=0, help="最多取几只股票，0=不限")
    parser.add_argument("--periods", default="1,5", help="前瞻周期逗号分隔")
    parser.add_argument("--horizon", type=int, default=5, help="真实样本前瞻收益天数")
    parser.add_argument("--step", type=int, default=2, help="样本锚点步长")
    parser.add_argument("--windows", type=int, default=3, help="不重叠时间窗数量")
    parser.add_argument("--top-k", type=int, default=20, help="进入影子权重生成的榜单条数")
    parser.add_argument("--ledger", default=str(DEFAULT_LEDGER), help="裁决账本路径")
    parser.add_argument("--record", action="store_true", help="实际写旁路账本；不带则仅演练")
    args = parser.parse_args()

    codes = (
        [c.strip() for c in args.codes.split(",") if c.strip()]
        if args.codes
        else DEFAULT_CODES.split(",")
    )
    periods = tuple(int(p) for p in args.periods.split(",") if p.strip())
    panels = _load_panels(Path(args.db), args.start, codes, args.limit_codes)
    if not panels:
        print(json.dumps({"error": "无可用日线面板", "governance_verdict": "watch"}, ensure_ascii=False))
        return 0

    result = run_verdict(
        panels,
        windows=args.windows,
        periods=periods,
        split_date=args.split,
        top_k=args.top_k,
        horizon=args.horizon,
        step=args.step,
    )
    recorded = False
    if args.record and "error" not in result:
        recorded = _append_ledger(Path(args.ledger), result)
    result["ledger_recorded"] = recorded
    result["dry_run"] = not args.record
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
