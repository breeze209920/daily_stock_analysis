#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
执行信号复盘（只读）
====================

把 intraday_execution_signals 当日/近期信号与 1m/5m 分钟后验收益对齐，
生成「信号命中率」回看表：买入类信号看信号后是否上涨、离场类看是否继续下跌。

口径：
- 触发bar = 信号时间（created_at）前最后一根K线，收益 = 触发bar收盘 → 触发bar+h 收盘（%）；
- 命中语义：entry_buy/buy → fwd_ret > 0；exit_*/reduce/sell → fwd_ret < 0；hold/watch 不计方向；
- 数据：DataFetcherManager 分钟K线（按 code×日期缓存，避免重复拉取）。

用法：
  python scripts/intraday_signal_review.py                 # 今日信号复盘
  python scripts/intraday_signal_review.py --days 5        # 近5个交易日
  python scripts/intraday_signal_review.py --codes 600519  --limit 200
  python scripts/intraday_signal_review.py --json review.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from src.services.intraday_execution_service import (  # noqa: E402
    IntradayExecutionService,  # noqa: E402
    _cn_now,  # noqa: E402
)
from src.storage import DatabaseManager, IntradayExecutionSignalRecord  # noqa: E402

DEFAULT_HORIZONS: Tuple[int, ...] = (1, 5)

# 信号类型 → 期望方向（up=信号后应上涨；down=信号后应下跌）
SEMANTICS: Dict[str, str] = {
    "entry_buy": "up",
    "buy": "up",
    "exit_stop": "down",
    "exit_signal": "down",
    "exit_take_profit": "down",
    "reduce": "down",
    "sell": "down",
    "strong_sell": "down",
}


def load_signals(day_from: date, day_to: date,
                 codes: Optional[List[str]] = None,
                 limit: int = 500) -> List[Dict[str, Any]]:
    """读取信号台账（只读）。"""
    IntradayExecutionService._ensure_signal_columns()
    db = DatabaseManager.get_instance()
    with db.get_session() as session:
        query = session.query(IntradayExecutionSignalRecord).filter(
            IntradayExecutionSignalRecord.trade_date >= day_from,
            IntradayExecutionSignalRecord.trade_date <= day_to,
        )
        if codes:
            query = query.filter(IntradayExecutionSignalRecord.code.in_(codes))
        rows = query.order_by(
            IntradayExecutionSignalRecord.trade_date.desc(),
            IntradayExecutionSignalRecord.created_at.desc(),
        ).limit(int(limit)).all()
        return [
            {
                "code": r.code,
                "name": r.name or "",
                "trade_date": r.trade_date,
                "signal_type": r.signal_type,
                "action": r.action,
                "score": r.score,
                "current_price": r.current_price,
                "created_at": r.created_at,
            }
            for r in rows
        ]


def _trigger_index(dates: pd.Series, signal_time) -> Optional[int]:
    """信号时间前最后一根K线的序号；无匹配返回 None。"""
    idx = None
    for i, t in enumerate(dates):
        if t <= signal_time:
            idx = i
        else:
            break
    return idx


def evaluate_signal(sig: Dict[str, Any], df: pd.DataFrame,
                    horizons: Tuple[int, ...]) -> Optional[Dict[str, Any]]:
    """单条信号与分钟后验对齐：返回触发bar与各 horizon 收益/命中。"""
    if df is None or df.empty or sig.get("created_at") is None:
        return None
    dates = pd.to_datetime(df["date"])
    if dates.dt.tz is not None:
        dates = dates.dt.tz_localize(None)
    idx = _trigger_index(dates, sig["created_at"])
    if idx is None:
        return None
    expected = SEMANTICS.get(sig.get("signal_type") or sig.get("action") or "")
    out: Dict[str, Any] = {
        "code": sig["code"], "name": sig.get("name") or "",
        "trade_date": sig.get("trade_date"), "signal_type": sig.get("signal_type"),
        "action": sig.get("action"), "score": sig.get("score"),
        "current_price": sig.get("current_price"), "expected": expected,
        "trigger_idx": idx, "horizons": {},
    }
    closes = pd.to_numeric(df["close"], errors="coerce")
    for h in horizons:
        if idx + h >= len(closes):
            continue
        base, fut = float(closes.iloc[idx]), float(closes.iloc[idx + h])
        if pd.isna(base) or pd.isna(fut) or base <= 0:
            continue
        fwd_ret = (fut / base - 1.0) * 100.0
        hit = None
        if expected == "up":
            hit = fwd_ret > 0
        elif expected == "down":
            hit = fwd_ret < 0
        out["horizons"][str(h)] = {"fwd_ret": round(fwd_ret, 3), "hit": hit}
    return out


def build_review(signals: List[Dict[str, Any]],
                 df_provider: Callable[[str, int], Any],
                 horizons: Tuple[int, ...] = DEFAULT_HORIZONS) -> Dict[str, Any]:
    """逐信号评估并按 信号类型×horizon 聚合命中率。"""
    evaluated = []
    df_cache: Dict[str, Any] = {}
    for raw in signals:
        sig = dict(raw)
        if isinstance(sig.get("created_at"), str):
            try:
                sig["created_at"] = datetime.fromisoformat(sig["created_at"])
            except ValueError:
                continue
        code = sig["code"]
        if code not in df_cache:
            try:
                df_cache[code] = df_provider(code, 8)  # 近8天窗口，覆盖历史信号
            except Exception:  # noqa: BLE001 - 单标的拉取失败不阻断
                df_cache[code] = None
        ev = evaluate_signal(sig, df_cache[code], horizons)
        if ev:
            evaluated.append(ev)

    agg: Dict[str, Any] = {}
    by_date: Dict[str, Dict[str, Any]] = {}
    for ev in evaluated:
        key = f"{ev['signal_type']}|{ev['action']}"
        bucket = agg.setdefault(key, {"signal_type": ev["signal_type"], "action": ev["action"],
                                      "count": 0, "horizons": {}})
        bucket["count"] += 1
        day = str(ev.get("trade_date") or "未知")
        day_bucket = by_date.setdefault(day, {h: {"n": 0, "hits": 0, "directional": 0}
                                               for h in (str(h) for h in horizons)})
        for h, r in ev["horizons"].items():
            hb = bucket["horizons"].setdefault(h, {"n": 0, "hits": 0, "directional": 0})
            hb["n"] += 1
            if r["hit"] is not None:
                hb["directional"] += 1
                hb["hits"] += 1 if r["hit"] else 0
            dh = day_bucket[h]
            dh["n"] += 1
            if r["hit"] is not None:
                dh["directional"] += 1
                dh["hits"] += 1 if r["hit"] else 0

    totals = {h: {"n": 0, "hits": 0, "directional": 0} for h in (str(h) for h in horizons)}
    for bucket in agg.values():
        for h, hb in bucket["horizons"].items():
            totals[h]["n"] += hb["n"]
            totals[h]["hits"] += hb["hits"]
            totals[h]["directional"] += hb["directional"]
    return {
        "signals_total": len(signals),
        "evaluated": len(evaluated),
        "by_type": agg,
        "by_date": {day: by_date[day] for day in sorted(by_date)},
        "totals": totals,
    }


def render_review(review: Dict[str, Any]) -> str:
    """终端回看表渲染。"""
    out: list[str] = []
    out.append(f"信号复盘：共 {review['signals_total']} 条信号，{review['evaluated']} 条完成后验对齐")
    out.append("")
    header = ("信号类型", "动作", "条数", "h1 方向n/命中率", "h5 方向n/命中率")
    out.append(" | ".join(header))
    out.append("-" * 90)
    for bucket in sorted(review["by_type"].values(), key=lambda b: -b["count"]):
        h1 = bucket["horizons"].get("1")
        h5 = bucket["horizons"].get("5")
        out.append(" | ".join([
            str(bucket["signal_type"]),
            str(bucket["action"]),
            str(bucket["count"]),
            _rate_cell(h1),
            _rate_cell(h5),
        ]))
    if not review["by_type"]:
        out.append("（无信号）")
    out.append("")
    out.append("合计命中率（方向样本口径）:")
    for h in sorted(review["totals"]):
        t = review["totals"][h]
        rate = "—" if not t["directional"] else f"{t['hits'] / t['directional'] * 100:.1f}%"
        out.append(f"  h{h}: {t['directional']} 个方向样本 / 命中 {t['hits']} → {rate}")
    if review.get("by_date"):
        out.append("")
        out.append("命中率走势（按日）:")
        trend_header = ("日期", "h1 方向n/命中率", "h5 方向n/命中率")
        out.append(" | ".join(trend_header))
        out.append("-" * 60)
        for day in review["by_date"]:
            d = review["by_date"][day]
            out.append(" | ".join([day, _rate_cell(d.get("1")), _rate_cell(d.get("5"))]))
    return "\n".join(out)


def _rate_cell(hb) -> str:
    if not hb or not hb["directional"]:
        return "—"
    return f"{hb['directional']} 个 / {hb['hits'] / hb['directional'] * 100:.1f}%"


def _default_df_provider(code: str, days: int):
    from data_provider.base import DataFetcherManager
    df, _ = DataFetcherManager().get_minute_data(code, days=days, interval="1m")
    return df


def main(argv: Optional[List[str]] = None,
         df_provider: Optional[Callable[[str, int], Any]] = None) -> int:
    parser = argparse.ArgumentParser(description="执行信号复盘（只读）")
    parser.add_argument("--days", type=int, default=1, help="复盘交易日窗口（默认今日）")
    parser.add_argument("--codes", nargs="*", default=None, help="限定股票代码")
    parser.add_argument("--limit", type=int, default=500, help="信号读取上限")
    parser.add_argument("--json", default=None, help="输出 JSON 报告路径（可选）")
    args = parser.parse_args(argv)

    day_to = _cn_now().date()
    day_from = day_to - timedelta(days=max(1, args.days) * 2)  # 含周末的日历窗口
    signals = load_signals(day_from, day_to, codes=args.codes, limit=args.limit)
    review = build_review(signals, df_provider or _default_df_provider)
    print(render_review(review))
    if args.json:
        out = Path(args.json)
        out.write_text(json.dumps({
            "generated_at": _cn_now().isoformat(),
            "days": args.days,
            "review": review,
        }, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(f"\nJSON 已输出: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
