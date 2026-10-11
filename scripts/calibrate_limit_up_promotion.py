#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""标定「连板晋级率」历史表（打板概率的先验）。

为什么需要
    打板表的「次日涨停概率」＝ 昨日同高度晋级率 × 封板质量启发式倍率。其中**基准**用的是
    「昨天一天」的同高度晋级率，样本常常只有 3~8 只，逐日剧烈跳动（实测近 15 个交易日
    2 板→3 板在 0%~71% 之间摆动），拿它当基准等于抽签。多日历史表则稳定得多
    （本仓库 2025-04 至 2026-10 全样本：1 板 15.5%、2 板 32.5%、3 板 45.5%、4 板 44.6%…）。

做什么
    只读仓库 ``data/warehouse.duckdb`` 的 ``daily_bars``，按「板块涨跌停口径」识别封板，
    统计「昨日 N 板 → 今日 N+1 板」的晋级比例，产出
    ``data/limit_up_promotion_calibration.json``：

        {"generated_at", "window_trading_days", "date_from", "date_to",
         "events", "overall_rate_pct", "by_height": {"1": {"n", "promoted", "rate_pct"}, ...}}

    运行时刻意不做联网请求；失败即非零退出，不产出半成品文件。

用法
    .venv/bin/python scripts/calibrate_limit_up_promotion.py                 # 近 250 个交易日
    .venv/bin/python scripts/calibrate_limit_up_promotion.py --window 500
    .venv/bin/python scripts/calibrate_limit_up_promotion.py --dry-run       # 只打印不落盘
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.price_limit import limit_up_sealed_mask  # noqa: E402 - 需先补 sys.path
from src.services.short_term_review_service import (  # noqa: E402 - 分档口径单点定义在服务层
    TURNOVER_BUCKET_RANGES,
    TURNOVER_BUCKETS,
)


def _warehouse_path() -> Path:
    raw = os.getenv("MARKET_QUANT_WAREHOUSE_PATH", "")
    path = Path(raw) if raw else ROOT / "data" / "warehouse.duckdb"
    return path if path.is_absolute() else ROOT / path


def _out_path() -> Path:
    raw = os.getenv("LIMIT_UP_PROMOTION_CALIBRATION_PATH", "")
    path = Path(raw) if raw else ROOT / "data" / "limit_up_promotion_calibration.json"
    return path if path.is_absolute() else ROOT / path


def build_calibration(window_trading_days: int = 250) -> Dict[str, Any]:
    import duckdb

    path = _warehouse_path()
    if not path.is_file():
        raise SystemExit(f"仓库不存在：{path}")
    con = duckdb.connect(str(path), read_only=True)
    try:
        dates = [
            row[0]
            for row in con.execute(
                "select distinct trade_date from daily_bars order by trade_date desc limit ?",
                (int(window_trading_days) + 1,),
            ).fetchall()
        ]
        if len(dates) < 2:
            raise SystemExit("仓库交易日不足，无法标定")
        date_from, date_to = min(dates), max(dates)
        df = con.execute(
            """
            select code, trade_date, high, close, pct_chg, turnover_rate
            from daily_bars
            where regexp_matches(code, '^[0-9]{6}') and trade_date >= ?
            order by code, trade_date
            """,
            (date_from,),
        ).fetchdf()
    finally:
        con.close()

    if df.empty:
        raise SystemExit("窗口内无 A 股日线数据")

    # 涨停判定走统一口径（src/core/price_limit.py），与打板概率台账共用同一套规则。
    df["sealed"] = limit_up_sealed_mask(df["code"], df["high"], df["close"], df["pct_chg"])

    block = (~df["sealed"]).groupby(df["code"]).cumsum()
    df["height"] = df["sealed"].groupby([df["code"], block]).cumsum().astype(int)
    df["next_sealed"] = df.groupby("code")["sealed"].shift(-1)

    events = df[(df["height"] > 0) & df["next_sealed"].notna()]
    by_height: Dict[str, Dict[str, Any]] = {}
    for height, group in events.groupby("height"):
        n = int(len(group))
        promoted = int(group["next_sealed"].sum())
        by_height[str(int(height))] = {
            "n": n,
            "promoted": promoted,
            "rate_pct": round(promoted / n * 100.0, 1) if n else None,
        }

    # 第二维：换手率。实测（250 日 / 18,893 事件）缩量涨停的晋级率远高于放量：
    #   2 板 <2% 58.4% vs 基准 30.2%；3 板 <2% 71.2% vs 44.0%；放量（>=20%）反而更低。
    # 该维度可从仓库直接复算、覆盖全市场，故并入基准（细档样本不足时回退只按高度）。
    by_height_turnover: Dict[str, Dict[str, Any]] = {}
    if "turnover_rate" in events.columns:
        for height, group in events.groupby("height"):
            for key in TURNOVER_BUCKETS:
                low, high = TURNOVER_BUCKET_RANGES[key]
                sub = group[(group["turnover_rate"] >= low) & (group["turnover_rate"] < high)]
                n = int(len(sub))
                if not n:
                    continue
                promoted = int(sub["next_sealed"].sum())
                by_height_turnover[f"{int(height)}|{key}"] = {
                    "n": n,
                    "promoted": promoted,
                    "rate_pct": round(promoted / n * 100.0, 1),
                }

    # 第三档兜底：只按换手（不分高度）。用于「该高度历史样本不足」的尾部标的
    # （如 9 板这种极少出现的高度），实测把它们的 Brier 从 0.3766 降到 0.3079（−18%），
    # 好过一律退回全体晋级率。
    by_turnover: Dict[str, Dict[str, Any]] = {}
    if "turnover_rate" in events.columns:
        for key in TURNOVER_BUCKETS:
            low, high = TURNOVER_BUCKET_RANGES[key]
            sub = events[(events["turnover_rate"] >= low) & (events["turnover_rate"] < high)]
            n = int(len(sub))
            if not n:
                continue
            promoted = int(sub["next_sealed"].sum())
            by_turnover[key] = {"n": n, "promoted": promoted, "rate_pct": round(promoted / n * 100.0, 1)}

    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "window_trading_days": int(window_trading_days),
        "date_from": str(date_from),
        "date_to": str(date_to),
        "events": int(len(events)),
        "overall_rate_pct": round(float(events["next_sealed"].mean()) * 100.0, 1) if len(events) else None,
        "by_height": by_height,
        "turnover_buckets": list(TURNOVER_BUCKETS),
        "by_height_turnover": by_height_turnover,
        "by_turnover": by_turnover,
    }


def _main() -> int:
    ap = argparse.ArgumentParser(description="标定连板晋级率历史表")
    ap.add_argument("--window", type=int, default=250, help="回看交易日数（默认 250）")
    ap.add_argument("--out", default="", help="输出路径，缺省 data/limit_up_promotion_calibration.json")
    ap.add_argument("--dry-run", action="store_true", help="只打印，不落盘")
    args = ap.parse_args()

    payload = build_calibration(window_trading_days=args.window)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if args.dry_run:
        return 0

    path = Path(args.out) if args.out else _out_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    print(f"已写入 {path}")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
