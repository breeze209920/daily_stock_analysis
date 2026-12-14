#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""3 日（SHORT_VERIFY_HORIZON）命中率复核工具 —— 口径 A（预测台账口径）。

设计原则：**不重写任何判定逻辑**，全部复用线上服务
``src.services.prediction_verification_service``：

* 命中规则 → ``PredictionVerificationService._is_hit``（由线上结算写入 ``verify_horizons[h].hit``）
* 聚合口径 → ``_pool_metrics`` / ``_pool_metrics_by_direction`` / ``_pool_metrics_by_score_bucket``
* 分值分档 → 模块常量 ``SCORE_BUCKETS``
* 基准定位 → ``_locate_base``（用于「还缺几个交易日」的精确推算）

因此本工具与线上台账**天然同源**，不存在口径漂移。

用法：
    python scripts/recheck_3d.py                          # 默认目标日 2026-10-09
    python scripts/recheck_3d.py --target 2026-10-09
    python scripts/recheck_3d.py --target 2026-10-09 --out-dir data/recheck_3d
    python scripts/recheck_3d.py --json                   # 机器可读输出到 stdout
    python scripts/recheck_3d.py --force                  # 忽略就绪门禁，强制出报告

退出码：
    0  就绪，已产出报告
    2  未就绪（目标日后仍有记录缺 3 日窗口数据），等待下一交易日
    1  运行异常
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from sqlalchemy import select  # noqa: E402

from src.services.prediction_verification_service import (  # noqa: E402
    SCORE_BUCKETS,
    SHORT_VERIFY_HORIZON,
    PredictionVerificationService,
    safe_json_loads,
)
from src.storage import StockPredictionRecord  # noqa: E402

DEFAULT_TARGET = "2026-10-09"
HORIZON = int(SHORT_VERIFY_HORIZON)  # 3


# ── 数据加载 ────────────────────────────────────────────────────────────────
def load_records(svc: PredictionVerificationService) -> List[StockPredictionRecord]:
    with svc.db.get_session() as session:
        return list(
            session.execute(
                select(StockPredictionRecord).order_by(
                    StockPredictionRecord.record_date, StockPredictionRecord.code
                )
            ).scalars().all()
        )


def h_entry(row: StockPredictionRecord, horizon: int = HORIZON) -> Optional[Dict[str, Any]]:
    verify = safe_json_loads(row.verify_horizons, {})
    entry = verify.get(str(horizon))
    if not isinstance(entry, dict) or "fwd_return" not in entry:
        return None
    return entry


def warehouse_series(
    svc: PredictionVerificationService, code: str
) -> Optional[Tuple[Any, Any, Any, Any, Any]]:
    """复用线上同一取数实现，返回 (source, dates, closes, highs, lows)。

    注意必须保留 pandas 对象原样返回：``_locate_base`` 内部使用 ``closes.iloc[...]``，
    转成 list 会直接抛 AttributeError。
    """
    raw = svc._read_warehouse_bars(code, svc.HISTORY_DAYS)
    return svc._prepare_bars("warehouse", raw)


def missing_days_for(row: StockPredictionRecord, svc: PredictionVerificationService) -> Optional[int]:
    """估算该记录还缺几个交易日才能凑齐 3 日窗口（1 表示只差 1 个交易日）。"""
    base = row.close
    if not base or base <= 0:
        return None
    ds = warehouse_series(svc, row.code)
    if ds is None:
        return None
    _source, dates, closes, _highs, _lows = ds
    if len(dates) == 0:
        return None
    base_idx, _ok = svc._locate_base(dates, closes, row.record_date, float(base))
    if base_idx is None:
        return None
    need_idx = base_idx + HORIZON
    if need_idx < len(dates):
        return 0
    return need_idx - (len(dates) - 1)


# ── 就绪判定 ────────────────────────────────────────────────────────────────
def build_readiness(
    svc: PredictionVerificationService, rows: List[StockPredictionRecord]
) -> Dict[str, Any]:
    cohorts: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        key = row.record_date.isoformat() if isinstance(row.record_date, date) else str(row.record_date)
        c = cohorts.setdefault(
            key,
            {
                "total": 0,
                "ready": 0,
                "pending": 0,
                "unverifiable": 0,
                "pending_days": [],
                "codes_pending": [],
                "codes_unverifiable": [],
            },
        )
        c["total"] += 1
        base = row.close
        if not base or float(base) <= 0:
            # 无基准价（未上市 / 上市首日无前收 / 无行情源代码）在结算端会被 ``base <= 0``
            # 永久跳过，永远拿不到 3 日判定。计入 unverifiable 而非 pending，
            # 否则门禁会被这类结构性脏数据永久卡死。
            c["unverifiable"] += 1
            if len(c["codes_unverifiable"]) < 6:
                c["codes_unverifiable"].append(row.code)
            continue
        if h_entry(row) is not None:
            c["ready"] += 1
        else:
            c["pending"] += 1
            md = missing_days_for(row, svc)
            if md is not None:
                c["pending_days"].append(md)
            if len(c["codes_pending"]) < 6:
                c["codes_pending"].append(row.code)

    calendar: List[date] = []
    try:
        ds = warehouse_series(svc, "000333")
        if ds is not None:
            calendar = list(ds[1])
    except Exception:  # noqa: BLE001
        calendar = []

    for _key, c in cohorts.items():
        worst = max(c["pending_days"]) if c["pending_days"] else 0
        c["pending_days"] = None  # 明细不重复输出
        c["worst_missing_days"] = worst
        c["state"] = "READY" if c["pending"] == 0 else ("WAITING(%d 个交易日)" % worst)
    return {
        "calendar_latest": calendar[-1].isoformat() if calendar else None,
        "calendar_len": len(calendar),
        "cohorts": dict(sorted(cohorts.items())),
    }


def is_ready(readiness: Dict[str, Any], target: str) -> Tuple[bool, str]:
    """门禁：目标日（含）之前的 cohort 必须全部具备 3 日窗口数据。"""
    blocker: List[str] = []
    for key, c in readiness["cohorts"].items():
        if key <= target and c["pending"] > 0:
            blocker.append("%s 缺 %d 条（还缺 %s 个交易日）" % (key, c["pending"], c["worst_missing_days"]))
    if blocker:
        return False, "；".join(blocker)
    return True, "全部 cohort 已具备 3 日窗口数据"


# ── 汇总（全部调用线上聚合方法） ────────────────────────────────────────────
def build_summary(svc: PredictionVerificationService, rows: List[StockPredictionRecord]) -> Dict[str, Any]:
    overall = svc._pool_metrics(rows, HORIZON)
    by_direction = svc._pool_metrics_by_direction(rows, HORIZON)
    by_bucket = svc._pool_metrics_by_score_bucket(rows, HORIZON)

    # 单调性：分值越高（越看多）命中率应越高
    ordered = [label for label, _lo, _hi in SCORE_BUCKETS]
    series: List[Dict[str, Any]] = []
    rates: List[float] = []
    for label in ordered:
        m = by_bucket.get(label) or {}
        rate = m.get("hit_rate")
        series.append(
            {
                "bucket": label,
                "samples": m.get("samples", 0),
                "directional": m.get("directional", 0),
                "hit_rate": rate,
                "avg_return": m.get("avg_return"),
            }
        )
        if rate is not None and (m.get("directional") or 0) > 0:
            rates.append(float(rate))

    if len(rates) < 2:
        monotonic = "样本不足"
    elif all(rates[i] <= rates[i + 1] for i in range(len(rates) - 1)):
        monotonic = "单调递增（分值越高命中率越高）"
    elif all(rates[i] >= rates[i + 1] for i in range(len(rates) - 1)):
        monotonic = "单调递减（反向）"
    else:
        monotonic = "非单调（分值暂不具备排序能力）"

    return {
        "horizon": HORIZON,
        "overall": overall,
        "by_direction": by_direction,
        "by_score_bucket": by_bucket,
        "bucket_series": series,
        "monotonicity": monotonic,
    }


# ── 报告渲染 ────────────────────────────────────────────────────────────────
def render_markdown(target: str, readiness: Dict[str, Any], summary: Dict[str, Any]) -> str:
    o = summary["overall"]
    lines: List[str] = []
    lines.append("# 3 日命中率复核（口径 A · 预测台账）")
    lines.append("")
    lines.append("- 生成时间：%s（服务器本地时间）" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    lines.append("- 目标日：%s" % target)
    lines.append("- 复盘窗口：预测基准日之后第 %d 个交易日收盘（线上 SHORT_VERIFY_HORIZON）" % HORIZON)
    lines.append("- 判定口径：线上 `_is_hit`（摩擦成本 0.15%、看多含 mae 止损熔断、震荡跑赢全市场中位数）")
    lines.append("- 日线来源：`warehouse.duckdb` 最新交易日 = %s" % readiness.get("calendar_latest"))
    lines.append("")
    lines.append("## 一、数据就绪")
    lines.append("")
    lines.append("| 预测日(cohort) | 条数 | 已有 3 日判定 | 待补 | 不可结算 | 状态 |")
    lines.append("|---|---|---|---|---|---|")
    for key, c in readiness["cohorts"].items():
        lines.append(
            "| %s | %d | %d | %d | %d | %s |"
            % (key, c["total"], c["ready"], c["pending"], c.get("unverifiable", 0), c["state"])
        )
    lines.append("")
    lines.append("## 二、总体 3 日表现")
    lines.append("")
    lines.append("| 指标 | 值 |")
    lines.append("|---|---|")
    lines.append("| 样本数 | %s |" % o.get("samples"))
    lines.append("| 可判定(有方向) | %s |" % o.get("directional"))
    lines.append("| **3 日命中率** | **%s%%** |" % o.get("hit_rate"))
    lines.append("| 反向偏离率 | %s%% |" % o.get("reverse_deviation_rate"))
    lines.append("| 平均收益 | %s |" % o.get("avg_return"))
    lines.append("")
    lines.append("## 三、按预测方向")
    lines.append("")
    lines.append("| 方向 | 样本 | 可判定 | 命中率 | 平均收益 |")
    lines.append("|---|---|---|---|---|")
    for d, m in sorted(summary["by_direction"].items()):
        lines.append(
            "| %s | %s | %s | %s%% | %s |" % (d, m.get("samples"), m.get("directional"), m.get("hit_rate"), m.get("avg_return"))
        )
    lines.append("")
    lines.append("## 四、按预测分值分档（区分度/单调性）")
    lines.append("")
    lines.append("| 分值档 | 样本 | 可判定 | 命中率 | 平均收益 |")
    lines.append("|---|---|---|---|---|")
    for b in summary["bucket_series"]:
        hr = b["hit_rate"]
        lines.append(
            "| %s | %s | %s | %s | %s |" % (b["bucket"], b["samples"], b["directional"], ("%s%%" % hr) if hr is not None else "-", b["avg_return"])
        )
    lines.append("")
    lines.append("**单调性判定：%s**" % summary["monotonicity"])
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", default=DEFAULT_TARGET, help="目标日 YYYY-MM-DD（默认 %s）" % DEFAULT_TARGET)
    ap.add_argument("--out-dir", default="", help="产出目录；给定则写 md+json")
    ap.add_argument("--json", action="store_true", help="输出机器可读 JSON 到 stdout")
    ap.add_argument("--force", action="store_true", help="忽略就绪门禁，强制出报告")
    args = ap.parse_args()

    svc = PredictionVerificationService()
    rows = load_records(svc)
    readiness = build_readiness(svc, rows)
    ready, reason = is_ready(readiness, args.target)

    if not ready and not args.force:
        payload = {"ready": False, "reason": reason, "target": args.target, "readiness": readiness}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print("[NOT_READY] 目标日 %s 尚未就绪：%s" % (args.target, reason))
            print("  日线最新交易日：%s" % readiness.get("calendar_latest"))
            for key, c in readiness["cohorts"].items():
                print("  - %s：%d 条，已判定 %d，待补 %d（%s）" % (key, c["total"], c["ready"], c["pending"], c["state"]))
        return 2

    summary = build_summary(svc, rows)
    md = render_markdown(args.target, readiness, summary)
    payload = {
        "ready": True,
        "reason": reason,
        "target": args.target,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "readiness": readiness,
        "summary": summary,
    }

    if args.out_dir:
        os.makedirs(args.out_dir, exist_ok=True)
        md_path = os.path.join(args.out_dir, "recheck_3d_%s.md" % args.target)
        json_path = os.path.join(args.out_dir, "recheck_3d_%s.json" % args.target)
        with open(md_path, "w", encoding="utf-8") as fh:
            fh.write(md)
        with open(json_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        print("[READY] 已产出：%s / %s" % (md_path, json_path))

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    elif not args.out_dir:
        print(md)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        print("[ERROR] %s" % exc, file=sys.stderr)
        import traceback

        traceback.print_exc()
        sys.exit(1)
