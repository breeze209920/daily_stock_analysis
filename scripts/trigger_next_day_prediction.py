# -*- coding: utf-8 -*-
"""触发一次真实的次日四价预测（确定性引擎档），可选写入次日预测台账。

用途
----
让 D1/D2/D3/D4 开关在**真实预测链路**上生效一次，产出可回读、可核对的样本；
不是实验脚本的 overlay 近似，而是走 ``jiayi_composite_score.predict_ohlc`` →
``next_day_four_price_all.build_all`` → ``_finalize_display_prices`` 的同一条生产路径。

设计约束
--------
1. **不新增预测逻辑**：全部复用 ``build_all`` / ``record_items_to_ledger``。
2. **默认不写台账**：台账对 ``(code, target_date)`` 是 ``INSERT OR IGNORE``（只留第一次），
   小样本冒烟写进去会挡住当晚全量运行的那份值。只有显式 ``--write`` 才写。
3. **默认不覆盖全量文件**：``build_all`` 缺省落到 ``data/next_day_four_price_all.json``，
   小样本跑会把全量结果换成几行。本脚本默认另存 ``data/kronos_tuning/trigger_preview.json``。
4. **盘中拒写**：09:15~15:05 锚点未收盘，``--write`` 会被拦下（``--force`` 可强写，
   仅用于确知昨收已确定的场景）。

用法
----
    python scripts/trigger_next_day_prediction.py                      # 5 只，只预览
    python scripts/trigger_next_day_prediction.py --codes 600519,000001 --write
    python scripts/trigger_next_day_prediction.py --limit 30 --write --json
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

DEFAULT_OUT = _ROOT / "data" / "kronos_tuning" / "trigger_preview.json"

SWITCH_KEYS = (
    "KRONOS_NEXT_DAY_CLOSE_MODE",
    "KRONOS_NEXT_DAY_HIGH_FLOOR_PCT",
    "KRONOS_NEXT_DAY_LOW_FLOOR_PCT",
    "KRONOS_NEXT_DAY_BAND_MODE",
)


def _num(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _switch_state() -> dict:
    """打印当前生效的开关（.env 已由 server 侧 setup_env 载入时这里可直接读到）。"""
    return {k: os.getenv(k) for k in SWITCH_KEYS}


def _describe(code: str, item: dict) -> dict:
    """标注 D1/D2 是否按开关作用于这只票（用价格关系判断，不看日志）。"""
    anchor = _num(item.get("prev_close"))
    high = _num(item.get("high"))
    low = _num(item.get("low"))
    close = _num(item.get("close"))
    high_floor = _num(os.getenv("KRONOS_NEXT_DAY_HIGH_FLOOR_PCT") or 0.0)
    low_floor = _num(os.getenv("KRONOS_NEXT_DAY_LOW_FLOOR_PCT") or 0.0)
    mode = (os.getenv("KRONOS_NEXT_DAY_CLOSE_MODE") or "model").strip().lower()
    # anchor 模式下落库的收盘价是**吸附到 tick 的昨收**，与原始 prev_close 最多差半个 tick，
    # 所以容差必须按该标的的 tick 取，不能用固定百分比。
    try:
        from src.services.kronos.service import _tick_size_for

        tol = _tick_size_for(code) / 2.0 + max(anchor * 1e-6, 1e-9)
    except Exception:  # noqa: BLE001 - 取不到 tick 时退化为 1 分钱
        tol = 0.01 + max(anchor * 1e-6, 1e-9)
    eps = max(anchor * 1e-6, 1e-9)
    try:
        from src.services.kronos.service import _tick_size_for

        tick = _tick_size_for(code)
    except Exception:  # noqa: BLE001 - 取不到 tick 时退化为 1 分钱
        tick = 0.01
    floor_high = floor_low = 0.0
    if high_floor and anchor > 0:
        floor_high = math.ceil(anchor * (1.0 + high_floor / 100.0) / tick - 1e-9) * tick
    if low_floor and anchor > 0:
        floor_low = math.floor(anchor * (1.0 - low_floor / 100.0) / tick + 1e-9) * tick
    return {
        "code": code,
        "name": item.get("name") or "",
        "source": item.get("source") or "",
        "as_of_date": item.get("as_of_date"),
        "target_date": item.get("target_date"),
        "anchor_close": round(anchor, 3),
        "open": round(_num(item.get("open")), 3),
        "high": round(high, 3),
        "low": round(low, 3),
        "close": round(close, 3),
        "close_mode": mode,
        "close_is_anchor": bool(anchor) and abs(close - anchor) <= tol,
        "high_floor_hit": bool(high_floor) and anchor > 0
        and high >= anchor * (1.0 + high_floor / 100.0) - eps,
        "low_floor_hit": bool(low_floor) and anchor > 0
        and low <= anchor * (1.0 - low_floor / 100.0) + eps,
        # bound = 地板**真正撑开**了这一侧（高低恰好落在 floor 价），hit 只说明「满足地板」
        "high_floor_bound": bool(high_floor) and abs(high - floor_high) <= tol,
        "low_floor_bound": bool(low_floor) and abs(low - floor_low) <= tol,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="触发真实次日四价预测（引擎档），可选写台账")
    ap.add_argument("--codes", default="", help="逗号分隔代码；缺省取量化快照前 N 只")
    ap.add_argument("--limit", type=int, default=5, help="未指定 --codes 时取前 N 只（默认 5）")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="四价 JSON 输出路径（默认独立预览文件）")
    ap.add_argument("--write", action="store_true", help="写入次日预测台账（默认只在文件里预览）")
    ap.add_argument("--force", action="store_true", help="交易时段内也强制写台账（慎用）")
    ap.add_argument("--json", action="store_true", help="只输出 JSON 摘要")
    args = ap.parse_args()

    from src.config import setup_env

    setup_env()

    from src.services.quant.next_day_four_price_all import _ledger_write_window_ok, build_all

    codes = [c.strip() for c in args.codes.split(",") if c.strip()] or None
    limit = 0 if codes else max(0, args.limit)

    window_ok = _ledger_write_window_ok()
    write = bool(args.write)
    if write and not window_ok and not args.force:
        print("[trigger] 当前处于 09:15~15:05 交易时段，锚点未收盘；按设计拒绝写台账。"
              "如确知昨收已确定，可加 --force。", file=sys.stderr)
        write = False

    payload = build_all(codes, limit=limit, out_path=args.out, record_ledger=write)
    items = payload.get("items") or {}
    rows = [_describe(code, item) for code, item in items.items()]

    summary = {
        "switches": _switch_state(),
        "out_path": str(args.out),
        "window_writable": window_ok,
        "requested_write": bool(args.write),
        "actual_write": write,
        "count": payload.get("count", len(items)),
        "failed_count": payload.get("failed_count"),
        "ledger": payload.get("ledger") or {},
        "rows": rows,
    }

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    print("开关:", summary["switches"])
    print("输出:", summary["out_path"], "| 可写台账:", window_ok,
          "| 本次写台账:", write, "| 台账结果:", summary["ledger"] or "未写")
    print("%-8s %-6s %-10s %8s %8s %8s %8s %6s %6s" % (
        "code", "source", "target", "anchor", "open", "high", "low", "close", "D1/D2"))
    for row in rows:
        flags = []
        if row["close_mode"] != "model":
            flags.append("D1" + ("✓" if row["close_is_anchor"] else "✗"))
        if row["high_floor_bound"]:
            flags.append("D2↑")
        if row["low_floor_bound"]:
            flags.append("D2↓")
        print("%-8s %-6s %-10s %8.2f %8.2f %8.2f %8.2f %6s %6s" % (
            row["code"], row["source"], str(row["target_date"]), row["anchor_close"],
            row["open"], row["high"], row["low"], "%.2f" % row["close"],
            "/".join(flags) or "-"))
    if not rows:
        print("[trigger] 没有生成任何预测，请检查数据仓库/量化快照是否可用。", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
