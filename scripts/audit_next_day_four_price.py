# -*- coding: utf-8 -*-
"""全量个股「次日四价」精度审计：预测 vs 仓库真实 bar 的逐字段偏差与约束校验。

为什么要这个脚本：
    ``next_day_four_price_all`` 只负责"生成四价"，此前**没有任何工具能量化四价的
    计算精度**——边界值（tick 吸附、涨跌停包络）、时间戳对齐（锚点日/目标日）、
    复权口径（预测锚点 vs 仓库实际 bar）这些问题只能靠肉眼翻 JSON 发现。
    本脚本把"精度"变成可复现的数字：逐字段偏差分布 + 物理约束违规 + 异常样本归因。

口径：
    预测：``predict_ohlc(code, tier=engine|panel)``（与生产同一函数）。
    基准：``data/warehouse.duckdb`` 的 ``daily_bars`` 在 ``target_date`` 的真实 OHLC。
    偏差：绝对差 / 相对差(%) / 折合 tick(=0.01) 数量；相对差以**实际值**为分母。

用法::

    python scripts/audit_next_day_four_price.py                    # 全量（慢，~20min）
    python scripts/audit_next_day_four_price.py --limit 200         # 抽样
    python scripts/audit_next_day_four_price.py --codes 600519,000001
    python scripts/audit_next_day_four_price.py --out reports/four_price_audit.json
"""

from __future__ import annotations

import argparse
import json
import logging
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
logger = logging.getLogger("FourPriceAudit")

TICK_SIZE = 0.01
FIELDS = ("open", "high", "low", "close")


# ----------------------------------------------------------------------
# 仓库真值
# ----------------------------------------------------------------------


def _warehouse_path() -> Path:
    return Path(__file__).resolve().parent.parent / "data" / "warehouse.duckdb"


def _bare(code: str) -> str:
    return str(code or "").strip().upper().split(".")[0]


def load_actual_bars(pairs: Sequence[Tuple[str, str]]) -> Dict[Tuple[str, str], Dict[str, float]]:
    """按 (bare_code, trade_date) 批量取真实 OHLC（一次查询，避免逐票 IO）。"""
    if not pairs:
        return {}
    path = _warehouse_path()
    if not path.is_file():
        logger.warning("[audit] 仓库不存在: %s", path)
        return {}
    import duckdb

    dates = sorted({d for _c, d in pairs if d})
    codes = sorted({c for c, _d in pairs if c})
    con = duckdb.connect(str(path), read_only=True)
    try:
        rows = con.execute(
            """
            SELECT code, strftime(trade_date, '%Y-%m-%d'), open, high, low, close, pct_chg
            FROM daily_bars
            WHERE trade_date IN (SELECT UNNEST(?::DATE[]))
              AND code IN (SELECT UNNEST(?::VARCHAR[]))
            """,
            [dates, codes],
        ).fetchall()
    finally:
        con.close()
    out: Dict[Tuple[str, str], Dict[str, float]] = {}
    for code, day, o, h, low, c, pct in rows:
        out[(str(code), str(day))] = {
            "open": float(o) if o is not None else None,
            "high": float(h) if h is not None else None,
            "low": float(low) if low is not None else None,
            "close": float(c) if c is not None else None,
            "pct_chg": float(pct) if pct is not None else None,
        }
    return out


def load_recent_closes(codes: Sequence[str], limit_days: int = 30) -> Dict[str, List[Tuple[str, float]]]:
    """取每只票最近若干交易日的 (date, close)，用于识别"目标日无 bar"是停牌还是其它。"""
    path = _warehouse_path()
    if not path.is_file() or not codes:
        return {}
    import duckdb

    con = duckdb.connect(str(path), read_only=True)
    try:
        rows = con.execute(
            """
            WITH ranked AS (
                SELECT code, trade_date, close,
                       row_number() OVER (PARTITION BY code ORDER BY trade_date DESC) AS rn
                FROM daily_bars
                WHERE code IN (SELECT UNNEST(?::VARCHAR[]))
            )
            SELECT code, strftime(trade_date, '%Y-%m-%d'), close
            FROM ranked WHERE rn <= ?
            ORDER BY code, trade_date DESC
            """,
            [list(codes), int(limit_days)],
        ).fetchall()
    finally:
        con.close()
    out: Dict[str, List[Tuple[str, float]]] = {}
    for code, day, close in rows:
        out.setdefault(str(code), []).append((str(day), float(close)))
    return out


# ----------------------------------------------------------------------
# 精度度量
# ----------------------------------------------------------------------


def _rel_pct(pred: float, actual: float) -> Optional[float]:
    if not actual:
        return None
    return (pred - actual) / actual * 100.0


def snap_half_up(price: float, tick: float = TICK_SIZE) -> float:
    """交易所口径的 tick 吸附（半值向上），与 ``round()`` 的半偶口径相对照。"""
    from decimal import ROUND_HALF_UP, Decimal

    return float(
        (Decimal(str(price)) / Decimal(str(tick))).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        * Decimal(str(tick))
    )


def _tick_aligned(price: float, tick: float = TICK_SIZE) -> bool:
    if price is None:
        return False
    ticks = price / tick
    return abs(ticks - round(ticks)) < 1e-6


def board_limit_rate(code: str, name: str = "") -> float:
    """板块涨跌停比例（与 ``src.core.price_limit.board_limit_rate`` 同口径）。"""
    try:
        from src.core.price_limit import board_limit_rate as _rate

        rate = _rate(_bare(code), name)
        if rate:
            return float(rate)
    except Exception:  # noqa: BLE001 - 兜底用代码前缀近似
        pass
    bare = _bare(code)
    if bare.startswith(("300", "301", "688", "689")):
        return 0.20
    if bare.startswith(("43", "83", "87", "88", "92")):
        return 0.30
    return 0.10


def analyse_one(
    code: str,
    pred: Dict[str, Any],
    actual: Optional[Dict[str, float]],
    *,
    name: str = "",
    anchor_close: Optional[float] = None,
) -> Dict[str, Any]:
    """单只标的的精度明细（纯函数，便于回归）。"""
    row: Dict[str, Any] = {
        "code": code,
        "name": name,
        "source": pred.get("source"),
        "as_of_date": pred.get("as_of_date"),
        "target_date": pred.get("target_date"),
        "prev_close": pred.get("prev_close"),
        "pred": {k: pred.get(k) for k in FIELDS},
        "flags": [],
    }
    # 时间戳对齐：target 必须是 anchor 之后的下一个交易日。
    anchor_day, target_day = str(pred.get("as_of_date") or "")[:10], str(pred.get("target_date") or "")[:10]
    if anchor_day and target_day:
        try:
            from datetime import date as _date

            from src.core.trading_calendar import nth_trading_day

            expected = nth_trading_day("cn", _date.fromisoformat(anchor_day), 2).isoformat()
            row["expected_target_date"] = expected
            if expected != target_day:
                row["flags"].append("target_not_next_session")
        except Exception:  # noqa: BLE001 - 日历不可用时不判定
            pass
    # 复权/口径一致性：预测锚点收盘 vs 仓库同一交易日的收盘。
    prev_close = pred.get("prev_close")
    if isinstance(prev_close, (int, float)) and prev_close > 0 and anchor_close:
        diff = float(prev_close) - float(anchor_close)
        row["anchor_close_diff_ticks"] = round(abs(diff) / TICK_SIZE, 3)
        row["anchor_close_rel_pct"] = round(diff / float(anchor_close) * 100.0, 4)
        if abs(diff) > TICK_SIZE + float(anchor_close) * 0.0005:
            row["flags"].append("anchor_close_mismatch")
    pred_prices = [pred.get(k) for k in FIELDS]
    if any(p is None or not isinstance(p, (int, float)) or p <= 0 for p in pred_prices):
        row["flags"].append("pred_missing_or_nonpositive")
    else:
        o, h, low, c = (float(p) for p in pred_prices)
        if low > min(o, c) + 1e-9:
            row["flags"].append("invariant_low_gt_body")
        if h < max(o, c) - 1e-9:
            row["flags"].append("invariant_high_lt_body")
        if h < low:
            row["flags"].append("invariant_high_lt_low")
        if not all(_tick_aligned(p) for p in pred_prices):
            row["flags"].append("off_tick_grid")
        snapped = [snap_half_up(p) for p in pred_prices]
        if any(abs(a - b) > 1e-9 for a, b in zip(pred_prices, snapped, strict=False)):
            row["flags"].append("tick_snap_mismatch_half_up")
            row["half_up_delta_ticks"] = [
                round((b - a) / TICK_SIZE, 4) for a, b in zip(pred_prices, snapped, strict=False)
            ]
        prev_close = pred.get("prev_close")
        if isinstance(prev_close, (int, float)) and prev_close > 0:
            rate = board_limit_rate(code, name)
            # 涨/跌停价 = 交易所口径的**可交易**边界（半值向上吸附到 tick），
            # 而不是 prev_close×(1±rate) 的实数乘积：例如 4.50×1.05 = 4.725 → 涨停价 4.73，
            # 用未吸附的 4.725 判定会把合法的 4.73 误报为越界。
            upper = snap_half_up(prev_close * (1.0 + rate)) + 1e-9
            lower = snap_half_up(prev_close * (1.0 - rate)) - 1e-9
            exceed = [
                field for field, value in zip(FIELDS, pred_prices, strict=False) if value > upper or value < lower
            ]
            if exceed:
                row["flags"].append("beyond_price_limit:" + ",".join(exceed))
                row["limit_rate"] = rate

    if actual is None:
        row["flags"].append("no_actual_bar")
        return row

    row["actual"] = {k: actual.get(k) for k in FIELDS}
    devs: Dict[str, Dict[str, float]] = {}
    for field in FIELDS:
        pred_v, act_v = pred.get(field), actual.get(field)
        if not isinstance(pred_v, (int, float)) or not isinstance(act_v, (int, float)) or not act_v:
            continue
        diff = float(pred_v) - float(act_v)
        devs[field] = {
            "abs": round(diff, 4),
            "abs_ticks": round(abs(diff) / TICK_SIZE, 3),
            "rel_pct": round(_rel_pct(float(pred_v), float(act_v)) or 0.0, 4),
        }
    row["dev"] = devs
    if devs and "close" in devs:
        row["close_abs_ticks"] = devs["close"]["abs_ticks"]
    if isinstance(pred.get("low"), (int, float)) and isinstance(actual.get("low"), (int, float)):
        row["covered_low"] = float(pred["low"]) <= float(actual["low"]) + 1e-9
    if isinstance(pred.get("high"), (int, float)) and isinstance(actual.get("high"), (int, float)):
        row["covered_high"] = float(pred["high"]) >= float(actual["high"]) - 1e-9
    return row


def _pct(values: Sequence[float], q: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
    return ordered[idx]


def summarise(rows: Sequence[Dict[str, Any]], *, elapsed: float) -> Dict[str, Any]:
    total = len(rows)
    with_actual = [r for r in rows if "actual" in r]
    flag_counts: Dict[str, int] = {}
    for row in rows:
        for flag in row.get("flags", []):
            key = flag.split(":")[0]
            flag_counts[key] = flag_counts.get(key, 0) + 1

    stats: Dict[str, Dict[str, Any]] = {}
    for field in FIELDS:
        abs_ticks = [r["dev"][field]["abs_ticks"] for r in with_actual if field in r.get("dev", {})]
        rel = [abs(r["dev"][field]["rel_pct"]) for r in with_actual if field in r.get("dev", {})]
        stats[field] = {
            "n": len(abs_ticks),
            "mae_ticks": round(statistics.fmean(abs_ticks), 3) if abs_ticks else None,
            "median_ticks": round(statistics.median(abs_ticks), 3) if abs_ticks else None,
            "p90_ticks": _pct(abs_ticks, 0.90),
            "p95_ticks": _pct(abs_ticks, 0.95),
            "mape_pct": round(statistics.fmean(rel), 4) if rel else None,
            "p90_mape_pct": _pct(rel, 0.90),
        }
    covered_low = [r for r in with_actual if r.get("covered_low") is not None]
    covered_high = [r for r in with_actual if r.get("covered_high") is not None]
    return {
        "total": total,
        "with_actual": len(with_actual),
        "coverage_actual": round(len(with_actual) / total, 4) if total else 0.0,
        "field_stats": stats,
        "band_coverage": {
            "low_le_actual_low": round(
                sum(1 for r in covered_low if r["covered_low"]) / len(covered_low), 4
            )
            if covered_low
            else None,
            "high_ge_actual_high": round(
                sum(1 for r in covered_high if r["covered_high"]) / len(covered_high), 4
            )
            if covered_high
            else None,
        },
        "flags": dict(sorted(flag_counts.items(), key=lambda kv: -kv[1])),
        "anchor_close_consistency": _anchor_stats(rows),
        "elapsed_seconds": round(elapsed, 2),
        "seconds_per_code": round(elapsed / total, 4) if total else None,
    }


def _anchor_stats(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """预测锚点收盘 vs 仓库同日收盘的偏差（复权/口径一致性指标）。"""
    ticks = [r["anchor_close_diff_ticks"] for r in rows if r.get("anchor_close_diff_ticks") is not None]
    rel = [abs(r["anchor_close_rel_pct"]) for r in rows if r.get("anchor_close_rel_pct") is not None]
    return {
        "n": len(ticks),
        "median_ticks": round(statistics.median(ticks), 3) if ticks else None,
        "p90_ticks": _pct(ticks, 0.90),
        "max_ticks": round(max(ticks), 3) if ticks else None,
        "median_rel_pct": round(statistics.median(rel), 4) if rel else None,
        "p90_rel_pct": _pct(rel, 0.90),
    }


def _top_exceptions(rows: Sequence[Dict[str, Any]], limit: int = 20) -> List[Dict[str, Any]]:
    ranked = [r for r in rows if r.get("close_abs_ticks") is not None]
    ranked.sort(key=lambda r: r["close_abs_ticks"], reverse=True)
    return ranked[:limit]


def main() -> int:
    ap = argparse.ArgumentParser(description="全量个股次日四价精度审计")
    ap.add_argument("--codes", default="", help="逗号分隔；缺省全量")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--tier", default="engine", choices=("engine", "panel"))
    ap.add_argument("--from-json", default="", help="审计既有四价 JSON（跳过在线预测）")
    ap.add_argument("--out", default="")
    ap.add_argument("--progress-every", type=int, default=250)
    args = ap.parse_args()

    started = time.time()
    failed = 0
    if args.from_json:
        raw = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
        items = raw.get("items") if isinstance(raw, dict) else None
        items = items if isinstance(items, dict) else {}
        codes = list(items.keys())
        if args.limit and args.limit > 0:
            codes = codes[: args.limit]
        preds: List[Tuple[str, Dict[str, Any]]] = [(code, dict(items[code] or {})) for code in codes]
        # JSON 产物自带 name，直接复用，避免从快照再读一次
        universe: Dict[str, Dict[str, Any]] = {
            code: {"name": (items[code] or {}).get("name") or ""} for code in codes
        }
    else:
        from src.services.quant.jiayi_composite_score import _load_quant_universe, predict_ohlc

        universe = _load_quant_universe()
        if args.codes.strip():
            codes = [c.strip() for c in args.codes.split(",") if c.strip()]
        else:
            codes = list(universe.keys())
        if args.limit and args.limit > 0:
            codes = codes[: args.limit]

        preds = []
        for idx, code in enumerate(codes, 1):
            try:
                pred = predict_ohlc(code, tier=args.tier)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[audit] %s 预测异常: %s", code, exc)
                pred = None
            if not pred:
                failed += 1
                continue
            preds.append((code, pred))
            if args.progress_every and idx % args.progress_every == 0:
                print(f"  … {idx}/{len(codes)} 预测完成，耗时 {time.time() - started:.0f}s", flush=True)

    pairs = [(_bare(code), str(pred.get("target_date") or "")[:10]) for code, pred in preds]
    anchor_pairs = [(_bare(code), str(pred.get("as_of_date") or "")[:10]) for code, pred in preds]
    actuals = load_actual_bars(pairs)
    anchor_bars = load_actual_bars(anchor_pairs)
    rows = [
        analyse_one(
            code,
            pred,
            actuals.get((_bare(code), str(pred.get("target_date") or "")[:10])),
            name=str(universe.get(code, {}).get("name") or ""),
            anchor_close=(
                (anchor_bars.get((_bare(code), str(pred.get("as_of_date") or "")[:10])) or {}).get("close")
            ),
        )
        for code, pred in preds
    ]
    elapsed = time.time() - started
    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "tier": args.tier,
        "source": args.from_json or f"predict_ohlc({args.tier})",
        "requested": len(codes),
        "predicted": len(preds),
        "prediction_failed": failed,
        "summary": summarise(rows, elapsed=elapsed),
        "exceptions": _top_exceptions(rows),
        "rows": rows,
    }
    out = Path(args.out) if args.out else Path("reports") / f"four_price_audit_{args.tier}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")

    s = report["summary"]
    print(
        json.dumps(
            {
                "out": str(out),
                "predicted": s["total"],
                "with_actual": s["with_actual"],
                "coverage_actual": s["coverage_actual"],
                "close_mae_ticks": s["field_stats"]["close"]["mae_ticks"],
                "close_mape_pct": s["field_stats"]["close"]["mape_pct"],
                "flags": s["flags"],
                "elapsed_seconds": s["elapsed_seconds"],
                "seconds_per_code": s["seconds_per_code"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
