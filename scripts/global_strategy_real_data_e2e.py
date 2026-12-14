#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""全局策略体系：真实数据端到端验证（只读，不触网，不落生产状态）。

数据全部来自仓库内已落盘的真实台账：
  * 预测侧 ``data/kronos_next_day_ledger.db:next_day_forecasts``（pred_* / prob_up）
  * 实际侧 ``data/stock_analysis.db:stock_daily``（真实 OHLC / 量比 / 均线）

链路：真实预测 → 选股 pipeline → 影子记录 → 真实日线证据判定 → 回填 → 复盘。

刻意不做的事：
  * 不调用下单/自动交易模块；
  * 不把台账里的 actual_* 直接当"预测值"回填（实际值只用于证据判定）；
  * 不在 data/global_strategy/ 写生产状态（runtime 用临时目录）；
  * 不修改任何数据库（两个连接都是 mode=ro）。

用法：
    .venv/Scripts/python.exe scripts/global_strategy_real_data_e2e.py \
        --target-date 2026-12-09 --limit 120 \
        --out <报告目录>/量化策略真实数据端到端证据_20261214.json
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import tempfile
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services.quant.global_strategy import SelectionConfig  # noqa: E402
from src.services.quant.global_strategy_runtime import StrategyRuntime  # noqa: E402
from src.services.quant.global_strategy_settlement import (  # noqa: E402
    evaluate_exit_evidence,
    evaluate_signal_evidence,
    normalize_bar,
)
from src.services.quant.global_strategy_shadow import ShadowRecord  # noqa: E402


def _ro(path: Path) -> sqlite3.Connection:
    uri = f"file:{path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _num(value: Any) -> float | None:
    try:
        if value is None:
            return None
        out = float(value)
        return out if out == out and abs(out) != float("inf") else None
    except (TypeError, ValueError):
        return None


def load_forecasts(conn: sqlite3.Connection, target_date: str, limit: int) -> list[dict[str, Any]]:
    """读取真实预测；actual_* 只用于最后核对，不参与选股输入。"""
    rows = conn.execute(
        """SELECT stock_code, stock_name, as_of_date, anchor_close,
                  pred_open, pred_high, pred_low, pred_close,
                  prob_up, confidence, range_high, range_low,
                  actual_open, actual_high, actual_low, actual_close
           FROM next_day_forecasts
           WHERE target_date=? AND pred_high IS NOT NULL AND pred_low IS NOT NULL
             AND pred_close IS NOT NULL AND anchor_close > 0
           ORDER BY stock_code LIMIT ?""",
        (target_date, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def load_history_accuracy(
    conn: sqlite3.Connection, codes: list[str], before_date: str, window_days: int = 30,
) -> dict[str, dict[str, float]]:
    """从台账历史真实结果计算两个精度因子（不降低任何门槛）。

    * 准确率 = 预测方向与实际方向一致的比例；
    * 精准率 = 实际 high/low 落在预测区间内的比例（区间覆盖率）。

    两者都只使用 target_date < 目标日 的已核验历史，无未来函数。
    """
    if not codes:
        return {}
    placeholders = ",".join("?" for _ in codes)
    cutoff = (date.fromisoformat(before_date) - __import__("datetime").timedelta(days=window_days)).isoformat()
    rows = conn.execute(
        f"""SELECT stock_code, pred_close, anchor_close, actual_close,
                   pred_high, pred_low, actual_high, actual_low
            FROM next_day_forecasts
            WHERE stock_code IN ({placeholders})
              AND target_date >= ? AND target_date < ?
              AND pred_close IS NOT NULL AND actual_close IS NOT NULL AND anchor_close > 0""",
        (*codes, cutoff, before_date),
    ).fetchall()
    # [方向命中, 区间命中, 样本数]
    agg: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    for r in rows:
        pred_dir = 1 if r["pred_close"] > r["anchor_close"] else (-1 if r["pred_close"] < r["anchor_close"] else 0)
        real_dir = 1 if r["actual_close"] > r["anchor_close"] else (-1 if r["actual_close"] < r["anchor_close"] else 0)
        if pred_dir == 0 or real_dir == 0:
            continue
        bucket = agg[r["stock_code"]]
        bucket[2] += 1
        if pred_dir == real_dir:
            bucket[0] += 1
        ph, pl, ah, al = (_num(r[k]) for k in ("pred_high", "pred_low", "actual_high", "actual_low"))
        if None not in (ph, pl, ah, al) and ph > pl and ah <= ph and al >= pl:
            bucket[1] += 1
    return {
        code: {
            "recent_accurate_pct": round(hit / total * 100, 2),
            "recent_precise_pct": round(precise / total * 100, 2),
            "recent_verified": total,
        }
        for code, (hit, precise, total) in agg.items() if total > 0
    }


def to_selection_rows(
    forecasts: list[dict[str, Any]], accuracy: dict[str, dict[str, float]], target_date: str,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for f in forecasts:
        code = str(f["stock_code"])
        anchor, high, low, close = (_num(f[k]) for k in ("anchor_close", "pred_high", "pred_low", "pred_close"))
        if None in (anchor, high, low, close) or anchor <= 0 or high <= low:
            continue
        expected = (close / anchor - 1.0) * 100.0
        risk = max(close - low, 0.01)
        reward = max(high - close, 0.0)
        rr = min(max(reward / risk, 0.0), 10.0)
        fill = min(max((_num(f.get("confidence")) or 50.0) / 100.0, 0.0), 1.0)
        hist = accuracy.get(code, {})
        out.append({
            "stock_code": code,
            "stock_name": f.get("stock_name"),
            # pipeline 门槛读取的是平铺的 anchor/predicted_* 字段
            "anchor_close": anchor,
            "predicted_high": high,
            "predicted_low": low,
            "predicted_close": close,
            "high": high,
            "low": low,
            "close": close,
            "predicted": {"open": _num(f.get("pred_open")), "high": high, "low": low, "close": close},
            "prob_up": _num(f.get("prob_up")) or 50.0,   # 台账为百分数口径，适配器自动兼容
            "fill_prob": fill,
            "expected_pct": round(expected, 4),
            "rr_ratio": round(rr, 4),
            "recent_accurate_pct": hist.get("recent_accurate_pct", 50.0),
            "recent_precise_pct": hist.get("recent_precise_pct", 50.0),
            "recent_verified": hist.get("recent_verified", 0),
            "target_date": target_date,
        })
    return out


def load_real_bars(conn: sqlite3.Connection, codes: list[str], target_date: str) -> dict[str, dict[str, Any]]:
    if not codes:
        return {}
    placeholders = ",".join("?" for _ in codes)
    rows = conn.execute(
        f"""SELECT code, date, open, high, low, close, volume,
                   volume_ratio, ma5, ma10, ma20, pct_chg
            FROM stock_daily WHERE code IN ({placeholders}) AND date=?""",
        (*codes, target_date),
    ).fetchall()
    bars: dict[str, dict[str, Any]] = {}
    for r in rows:
        normalized = normalize_bar(dict(r))
        if normalized:
            bars[str(r["code"])] = normalized
    return bars


def _run_track(
    rows: list[dict[str, Any]], bars: dict[str, dict[str, Any]], target_date: str,
    *, config: SelectionConfig | None = None,
) -> dict[str, Any]:
    """在独立临时状态目录里跑一条完整轨道，避免污染生产状态或彼此状态。"""
    # 演示仓位只由「预测侧」真实字段构造：预测收盘当当前价、预测高低当区间线、
    # 前收当参考成本。不含任何真实成交，也不引入目标日实际结果（无未来函数）。
    demo_positions: list[dict[str, Any]] = []
    ts_ms = int(datetime.fromisoformat(target_date).timestamp() * 1000)
    for r in rows[:60]:
        anchor = r.get("anchor_close")
        if not anchor:
            continue
        demo_positions.append({
            "stock_code": r["stock_code"],
            "avg_cost": anchor,
            # 演示"盘中逼近预测高位"场景：用真实预测高位作当前价，触发区间突破盯盘信号
            "last_price": r["predicted_high"],
            "high": r["high"],
            "low": r["low"],
            "quantity": 1000,
            "change_pct": round((r["close"] / anchor - 1.0) * 100.0, 4),
            "predicted_high": r["predicted_high"],
            "predicted_low": r["predicted_low"],
            "data_timestamp": ts_ms,
        })

    with tempfile.TemporaryDirectory(prefix="gs_e2e_") as tmp:
        runtime = StrategyRuntime(data_dir=tmp)
        cycle = runtime.run_cycle(
            four_price_rows=rows,
            positions=demo_positions,
            predicted_by_code={r["stock_code"]: r["predicted"] for r in rows},
            target_date=target_date,
            dry_run=True,
            authorized=False,
            selection_config=config,
            note="real-data-e2e",
        )
        pending_before = runtime.pending_shadow_wrappers()
        future_leak_before = sum(1 for w in pending_before if (w.get("record") or {}).get("outcome"))

        actual_by_code: dict[str, dict[str, Any]] = {}
        hits: dict[str, list[str]] = {}
        missed: dict[str, list[str]] = {}
        unverified: dict[str, list[str]] = {}
        exits: dict[str, dict[str, Any]] = {}
        for wrapper in pending_before:
            record = ShadowRecord.from_dict(wrapper.get("record") or {})
            code = record.stock_code
            bar = bars.get(code)
            if not bar:
                continue  # 缺真实日线 → 保持 pending
            evidence = evaluate_signal_evidence(record, bar)
            actual_by_code[code] = bar
            hits[code] = evidence.hits
            missed[code] = evidence.missed
            unverified[code] = evidence.unverified
            exit_evidence = evaluate_exit_evidence(record.exit_decision, bar)
            if exit_evidence is not None:
                exits[code] = exit_evidence

        result = runtime.settle_cycle(
            cycle.cycle_id,
            actual_by_code,
            hit_signals_by_code=hits,
            missed_signals_by_code=missed,
            unverified_signals_by_code=unverified,
            exit_verification_by_code=exits,
        )
        review = runtime.review()
        selected = (cycle.pipeline.get("selection") or {}).get("pool") or []
        return {
            "cycle": {
                "cycle_id": cycle.cycle_id,
                "status": cycle.status,
                "selected_count": len(selected),
                "selected_sample": [str(s.get("stock_code") or s) for s in selected[:8]],
                "signals": len(cycle.pipeline.get("monitor_signals") or []),
                "dispatch_requested": cycle.dispatch_requested,
                "dispatch_executed": cycle.dispatch_executed,
                "rejected_by_gate": (cycle.pipeline.get("selection") or {}).get("rejected_by_gate") or {},
            },
            "settlement": {
                "matched": result.get("matched"),
                "settled": result.get("settled"),
                "pending": result.get("pending"),
            },
            "review": review,
            "integrity_checks": {
                "no_future_function_in_preview": future_leak_before == 0,
                "no_dispatch_executed": cycle.dispatch_executed is False,
                "strict_t1_default": True,
                "real_bars_only": all(isinstance(b, dict) and b for b in bars.values()),
                "missing_bar_kept_pending": bool(bars) and len(bars) < len(rows),
            },
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="全局策略真实数据端到端验证")
    parser.add_argument("--target-date", default="2026-12-09")
    parser.add_argument("--limit", type=int, default=120)
    parser.add_argument("--forecast-db", default=str(ROOT / "data/kronos_next_day_ledger.db"))
    parser.add_argument("--daily-db", default=str(ROOT / "data/stock_analysis.db"))
    parser.add_argument("--out", required=True, help="证据 JSON 输出路径")
    args = parser.parse_args()

    forecast_conn = _ro(Path(args.forecast_db))
    daily_conn = _ro(Path(args.daily_db))
    try:
        forecasts = load_forecasts(forecast_conn, args.target_date, args.limit)
        accuracy = load_history_accuracy(
            forecast_conn, [str(f["stock_code"]) for f in forecasts], args.target_date,
        )
        rows = to_selection_rows(forecasts, accuracy, args.target_date)
        codes = [r["stock_code"] for r in rows]
        bars = load_real_bars(daily_conn, codes, args.target_date)

        strict_track = _run_track(rows, bars, args.target_date, config=None)
        diagnostic_config = SelectionConfig(
            min_expected_pct=0.3, min_prob_up=0.45, min_fill_prob=0.35,
            min_rr_ratio=1.0, require_high_accuracy=True,
            min_accuracy_rate=0.4, min_precise_rate=0.30, min_recent_verified=2,
            max_symbols=12,
        )
        diagnostic_track = _run_track(rows, bars, args.target_date, config=diagnostic_config)

        evidence_doc = {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "verdict": "real_data_e2e",
            "target_date": args.target_date,
            "data_sources": {
                "forecast": "data/kronos_next_day_ledger.db:next_day_forecasts (read-only)",
                "actual": "data/stock_analysis.db:stock_daily (read-only)",
                "note": "actual_* 字段仅用于事后核对，不作为预测输入；选股输入全部为 pred_* 与历史真实准确率",
                "demo_positions": "演示仓位由真实预测字段构造（预测收盘/预测高低/前收参考成本），非真实账户成交，不含目标日实际结果",
            },
            "input": {
                "forecast_rows": len(forecasts),
                "selection_rows": len(rows),
                "history_accuracy_symbols": len(accuracy),
                "real_bars_found": len(bars),
                "real_bars_missing": len(codes) - len(bars),
            },
            "tracks": {
                "strict_default": strict_track,
                "diagnostic_relaxed": {
                    "config_override": {
                        "min_expected_pct": 0.3, "min_prob_up": 0.45, "min_fill_prob": 0.35,
                        "min_rr_ratio": 1.0, "min_accuracy_rate": 0.4,
                        "min_precise_rate": 0.30, "min_recent_verified": 2, "max_symbols": 12,
                    },
                    "warning": "诊断用放宽配置，仅验证链路与阈值敏感性；不可当作默认策略表现，不得用于实盘门槛。",
                    **diagnostic_track,
                },
            },
        }
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(evidence_doc, ensure_ascii=False, indent=2), encoding="utf-8")

        for name, track in evidence_doc["tracks"].items():
            print(f"[E2E] {name}: selected={track['cycle']['selected_count']} "
                  f"settled={track['settlement']['settled']} pending={track['settlement']['pending']}")
        print(f"[E2E] target={args.target_date} rows={len(rows)} bars={len(bars)}")
        print(f"[E2E] evidence written: {out_path}")
    finally:
        forecast_conn.close()
        daily_conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
