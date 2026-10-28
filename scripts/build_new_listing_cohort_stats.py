#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""构建「新股上市初期」统计先验（``listing-prior-v1``）。

背景
----
A 股新股上市初期日线不足 30 根时，量化引擎（需 ≥30 根）与兜底路径（需 ≥20 根）都算不出
次日四价，全量四价会出现 10 余只「无法预测」。本脚本从本地日线仓库统计**同板块 × 上市
第 N 个交易日**的次日分布，产出 ``data/new_listing_cohort_stats.json``，供
``src/services/kronos/new_listing_prior.py`` 在预测时按中位数外推降级四价。

口径
----
- 只取「真新股」：首根 bar 必须晚于仓库起点（首根 bar == 仓库最早交易日的老股无法与
  「仓库开库当天上市」区分，一律排除，宁可少统计也不误把老股当新股）。
- 窗口默认 24 个月（``--months``），实际起点取 ``max(窗口起点, 仓库起点 + 1 天)``。
- 分组：``board(BJ / KC_CY / MAIN) × age(1..19)``；age 为**锚点**（预测时已知的交易日数），
  样本 = 锚点次日（第 age+1 根 bar）相对锚点的分布。
- 每个样本记录 5 个比值，便于预测层按中位数外推并用留一法（排除自身）复算：
  ``close_ret``  次日收盘 / 锚点收盘 − 1
  ``gap``        次日开盘 / 锚点收盘 − 1
  ``high_excess`` 次日最高 / max(次日开, 次日收) − 1
  ``low_excess`` min(次日开, 次日收) / 次日最低 − 1
  ``amplitude``  (次日最高 − 次日最低) / 锚点收盘
- 只落**原始样本**与聚合摘要；合并桶（1-2 / 3-5 / 6-10 / 11-19）、板块级与留一法都在
  预测时按需计算，避免在产物里固化一份容易与样本失配的聚合值。

用法
----
    python scripts/build_new_listing_cohort_stats.py
    python scripts/build_new_listing_cohort_stats.py --months 24 --out data/new_listing_cohort_stats.json
"""
from __future__ import annotations

import argparse
import json
import logging
import statistics
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

logger = logging.getLogger("NewListingCohortStats")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DEFAULT_OUT = ROOT / "data" / "new_listing_cohort_stats.json"

#: 统计/预测**共用**的口径常量（单一真源在预测模块里，避免两边漂移）
from src.services.kronos.new_listing_prior import (  # noqa: E402
    AGE_BUCKETS,
    MAX_AGE,
    MIN_SAMPLES,
    SAMPLE_FIELDS,
    board_of,
)

#: 供测试与外部脚本复用的公开入口
__all__ = ["build_stats", "collect_samples", "load_new_listing_bars", "main"]


def _as_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def _warehouse_path() -> Path:
    import os

    raw = os.getenv("MARKET_QUANT_WAREHOUSE_PATH", "")
    path = Path(raw) if raw else ROOT / "data" / "warehouse.duckdb"
    return path if path.is_absolute() else ROOT / path


def load_new_listing_bars(
    con,
    effective_start: date,
    warehouse_min: date,
) -> Any:
    """读取「首根 bar 落在 effective_start 之后」的真新股日线（按代码、日期升序）。"""
    return con.execute(
        """
        WITH firsts AS (
            SELECT code, MIN(trade_date) AS first_date FROM daily_bars GROUP BY code
        )
        SELECT b.code, b.trade_date, b.open, b.high, b.low, b.close
        FROM daily_bars b
        JOIN firsts f ON f.code = b.code
        WHERE f.first_date > ? AND f.first_date >= ? AND b.trade_date >= f.first_date
        ORDER BY b.code, b.trade_date
        """,
        [warehouse_min, effective_start],
    ).df()


def _ratio_metrics(anchor_close: float, nxt: Dict[str, float]) -> Optional[Dict[str, float]]:
    """由锚点收盘与次日 bar 计算 5 个比值；价格非法时返回 None（不臆造样本）。"""
    o, h, low, c = nxt["open"], nxt["high"], nxt["low"], nxt["close"]
    if min(anchor_close, o, h, low, c) <= 0 or h < low:
        return None
    base_high = max(o, c)
    base_low = min(o, c)
    if base_high <= 0 or base_low <= 0 or low <= 0:
        return None
    return {
        "close_ret": c / anchor_close - 1.0,
        "gap": o / anchor_close - 1.0,
        "high_excess": h / base_high - 1.0,
        "low_excess": base_low / low - 1.0,
        "amplitude": (h - low) / anchor_close,
    }


def collect_samples(frame: Any) -> Dict[str, List[List[Any]]]:
    """按 ``board:age`` 收集样本：``[[code, close_ret, gap, high_excess, low_excess, amplitude], ...]``。"""
    cells: Dict[str, List[List[Any]]] = {}
    if frame is None or frame.empty:
        return cells
    for code, group in frame.groupby("code", sort=False):
        rows = group.sort_values("trade_date").reset_index(drop=True)
        if len(rows) < 2:
            continue
        board = board_of(str(code))
        max_age = min(MAX_AGE, len(rows) - 1)
        for age in range(1, max_age + 1):
            anchor_close = float(rows.at[age - 1, "close"])
            nxt_row = rows.iloc[age]
            nxt = {
                "open": float(nxt_row["open"]),
                "high": float(nxt_row["high"]),
                "low": float(nxt_row["low"]),
                "close": float(nxt_row["close"]),
            }
            metrics = _ratio_metrics(anchor_close, nxt)
            if metrics is None:
                continue
            cells.setdefault(f"{board}:{age}", []).append(
                [str(code)] + [round(float(metrics[f]), 6) for f in SAMPLE_FIELDS]
            )
    return cells


def _median(values: Iterable[float]) -> Optional[float]:
    data = [float(v) for v in values]
    return round(statistics.median(data), 6) if data else None


def _percentile(values: Iterable[float], q: float) -> Optional[float]:
    data = sorted(float(v) for v in values)
    if not data:
        return None
    if len(data) == 1:
        return round(data[0], 6)
    pos = (len(data) - 1) * q
    lower = int(pos)
    upper = min(lower + 1, len(data) - 1)
    frac = pos - lower
    return round(data[lower] + (data[upper] - data[lower]) * frac, 6)


def summarize_cells(cells: Dict[str, List[List[Any]]]) -> Dict[str, Dict[str, Any]]:
    """每格聚合摘要（供审计 / 前端展示样本量；预测仍用原始样本 + 留一法）。"""
    summary: Dict[str, Dict[str, Any]] = {}
    for key, samples in sorted(cells.items()):
        board, age_text = key.split(":", 1)
        close_rets = [s[1] for s in samples]
        gaps = [s[2] for s in samples]
        highs = [s[3] for s in samples]
        lows = [s[4] for s in samples]
        amps = [s[5] for s in samples]
        summary[key] = {
            "board": board,
            "age": int(age_text),
            "n": len(samples),
            "close_p25": _percentile(close_rets, 0.25),
            "close_p50": _median(close_rets),
            "close_p75": _percentile(close_rets, 0.75),
            "gap_p50": _median(gaps),
            "high_excess_p50": _median(highs),
            "low_excess_p50": _median(lows),
            "amplitude_p50": _median(amps),
        }
    return summary


def build_stats(months: int = 24, *, today: Optional[date] = None) -> Dict[str, Any]:
    """读取仓库并返回完整统计产物（同时用于单测注入 today）。"""
    from src.utils.duckdb_read import open_duckdb_readonly

    path = _warehouse_path()
    if not path.is_file():
        raise FileNotFoundError(f"日线仓库不存在: {path}")

    ref = today or date.today()
    requested_start = ref - timedelta(days=int(round(months * 30.44)))
    con = open_duckdb_readonly(str(path))
    try:
        bounds = con.execute("SELECT MIN(trade_date), MAX(trade_date) FROM daily_bars").fetchone()
        warehouse_min = _as_date(bounds[0]) if bounds else None
        warehouse_max = _as_date(bounds[1]) if bounds else None
        if warehouse_min is None:
            return {
                "version": "listing-prior-v1",
                "generated_at": datetime.now().isoformat(timespec="seconds"),
                "window": {
                    "months": int(months),
                    "requested_start": requested_start.isoformat(),
                    "effective_start": None,
                    "warehouse_min": None,
                    "warehouse_max": None,
                    "note": "日线仓库为空，未生成任何样本",
                },
                "cells": {},
                "samples": {},
            }
        effective_start = max(requested_start, warehouse_min + timedelta(days=1))
        frame = load_new_listing_bars(con, effective_start, warehouse_min)
    finally:
        con.close()

    cells = collect_samples(frame)
    summary = summarize_cells(cells)
    total_samples = sum(len(v) for v in cells.values())
    return {
        "version": "listing-prior-v1",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "window": {
            "months": int(months),
            "requested_start": requested_start.isoformat(),
            "effective_start": effective_start.isoformat(),
            "warehouse_min": warehouse_min.isoformat() if warehouse_min else None,
            "warehouse_max": warehouse_max.isoformat() if warehouse_max else None,
            # 说明：仓库首日上市的老股无法与「仓库开库」区分，统一排除。
            "note": "首根 bar 必须晚于仓库最早交易日；窗口起点取 max(requested_start, warehouse_min+1d)",
        },
        "min_samples": MIN_SAMPLES,
        "max_age": MAX_AGE,
        "age_buckets": {name: [lo, hi] for name, lo, hi in AGE_BUCKETS},
        "cells": summary,
        "samples": cells,
        "totals": {
            "cells": len(cells),
            "samples": total_samples,
            "codes": int(frame["code"].nunique()) if frame is not None and not frame.empty else 0,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="构建新股上市初期统计先验（listing-prior-v1）")
    parser.add_argument("--months", type=int, default=24, help="回看窗口（月），默认 24")
    parser.add_argument("--out", default="", help="产物路径，默认 data/new_listing_cohort_stats.json")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    payload = build_stats(months=args.months)
    out_path = Path(args.out) if args.out else DEFAULT_OUT
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    cells = payload.get("cells") or {}
    thin = {k: v["n"] for k, v in cells.items() if v.get("n", 0) < MIN_SAMPLES}
    summary = {
        "out": str(out_path),
        "window": payload.get("window"),
        "totals": payload.get("totals"),
        "cells": {k: v["n"] for k, v in sorted(cells.items())},
        "thin_cells": thin,
        "thin_count": len(thin),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
