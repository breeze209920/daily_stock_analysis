# -*- coding: utf-8 -*-
"""四价收盘口径一致性守卫（只读观测项）。

为什么需要（2026-12-14 全链路评估 P0-1）：
    四价强弱榜读台账 ``next_day_forecasts.pred_close``，盯盘读全量产物
    ``next_day_four_price_all.json.items[*].close``。二者对同一目标日、同一锚点、
    同一模型原始收盘可能给出不同的「展示收盘价」——台账路径把收盘 clamp 回 OHLC
    包络（部分行 ``pred_close == pred_low``），全量产物走 blend 口径
    ``anchor + k*(model_raw-close-anchor)``。首写锁定（INSERT OR IGNORE）让首写
    批次永久占据该 (code, target_date)，下游因此拿到两套基准。

    这不是计算错误而是「同一语义字段两套实现」。本脚本把
    ``.claude/_tmp/chain_align_check.py`` 的一次性核验固化为可复跑守卫：量化同一
    目标日两产物 close 的不一致率 / 中位偏差 / 最大偏差，超阈值时给出非零退出码。

设计约束（遵循 AGENTS.md 稳定性护栏）：
    - **只读**：不写台账、不写产物、不改任何生产路径；
    - **默认不阻断**：默认只报告，退出码 0；仅 ``--strict`` 时超阈值返回 2；
    - **无硬编码路径**：数据位置由参数/环境变量给出，便于测试注入与顺规；
    - **同源判定**：只比较两产物都存在的交集，且每只票取台账最新 ``predicted_at``。

方向口径模式（``--direction``，2026-12-14 三轮打磨）：
    评估报告里的「四价方向命中率 47.0%」用的是 ``sign(pred_close - anchor)`` 硬判，
    绕过了生产侧 ``pred_direction`` 的 0.05% 死区（``_GRADE_FLAT_PCT``）。实测被死区
    排除的 10.5% 样本，其 close 微小符号是噪声，命中率仅 7.86%，把全域拖到 47.02%；
    消费生产字段后为 51.61%，且逐日 20/20 天更优。本模式把这套归因固化为可复跑守卫，
    给出「原始口径 / 生产口径 / 死区扫描 / 分档」四组读数，生产口径低于阈值时可告警。

用法::

    python scripts/guard_four_price_caliber.py
    python scripts/guard_four_price_caliber.py --target-date 2026-12-14 --max-mismatch-pct 1.0 --strict
    python scripts/guard_four_price_caliber.py --direction
    python scripts/guard_four_price_caliber.py --direction --min-hit-pct 50.0 --strict
    python scripts/guard_four_price_caliber.py --params
    python scripts/guard_four_price_caliber.py --params --strict

批次留痕模式（``--params``，2026-12-14 五轮打磨）：
    「计算逻辑口径一致」停在"部分"的可观测性根因：台账每行带 ``params_json``，
    而全量产物顶层只有 generated_at/status/assessment/coverage 等运营字段，无口径留痕，
    两批次是否同配置无法自动核验。本模式输出产物顶层键、台账留痕覆盖率与解析后的
    配置对照；默认只报告，``--strict`` 时产物缺留痕返回 2。不改写任何产物或台账。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

#: 独立运行（``python scripts/guard_*.py``）时仓库根不在 sys.path，显式注入，
#: 与 backtest_kronos_ohlc_accuracy.py 的做法一致；作为模块被 import 时无副作用。
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

#: 默认阈值：两产物 close 不一致率超过 1% 视为口径漂移（报告 P0-1 建议值）。
DEFAULT_MAX_MISMATCH_PCT = 1.0
#: 相对偏差超过该值才算「不一致」（过滤浮点噪声 / 分币取整）。
DEFAULT_REL_TOL_PCT = 0.01


def _default_ledger_path() -> Path:
    override = (os.getenv("KRONOS_NEXT_DAY_LEDGER_DB") or "").strip()
    return Path(override) if override else Path("data/kronos_next_day_ledger.db")


def _default_artifact_path() -> Path:
    from src.services.quant.next_day_four_price_all import data_path

    return data_path()


def _latest_ledger_closes(conn: sqlite3.Connection, target_date: str) -> Dict[str, float]:
    """取台账某目标日每只票最新写入行的 pred_close（与四价榜取数口径一致）。"""
    rows = conn.execute(
        """
        SELECT t.stock_code, t.pred_close
        FROM next_day_forecasts t
        WHERE t.target_date LIKE ?
          AND t.predicted_at = (
              SELECT MAX(p.predicted_at) FROM next_day_forecasts p
              WHERE p.stock_code = t.stock_code AND p.target_date LIKE ?
          )
          AND t.pred_close > 0
          AND t.unavailable_reason IS NULL
        """,
        (f"{target_date}%", f"{target_date}%"),
    ).fetchall()
    out: Dict[str, float] = {}
    for code, pred_close in rows:
        try:
            out[str(code)] = float(pred_close)
        except (TypeError, ValueError):
            continue
    return out


def compare_calibers(
    *,
    ledger_db: Path,
    artifact_json: Path,
    target_date: Optional[str] = None,
    rel_tol_pct: float = DEFAULT_REL_TOL_PCT,
) -> Dict[str, Any]:
    """对比台账与全量产物在同一目标日的展示收盘价口径。

    返回可直接 ``json.dumps`` 的字典；任何输入缺失都返回 ``status="unavailable"``，
    绝不抛异常打断调用方（观测项不能拖垮主流程）。
    """
    rel_tol = max(0.0, float(rel_tol_pct))
    try:
        payload = json.loads(Path(artifact_json).read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - 产物不可读时降级为 unavailable
        return {"status": "unavailable", "reason": f"artifact_unreadable: {exc}"}

    items = payload.get("items")
    if not isinstance(items, dict) or not items:
        return {"status": "unavailable", "reason": "artifact_empty"}

    dated: Dict[str, Dict[str, Any]] = {}
    for code, raw in items.items():
        if not isinstance(raw, dict):
            continue
        day = str(raw.get("target_date") or "")[:10]
        if day:
            dated[str(code)] = {"day": day, "raw": raw}
    if not dated:
        return {"status": "unavailable", "reason": "artifact_no_target_date"}

    chosen = target_date or max(v["day"] for v in dated.values())
    artifact_closes: Dict[str, float] = {}
    for code, item in dated.items():
        if item["day"] != chosen:
            continue
        try:
            close = float(item["raw"].get("close"))
        except (TypeError, ValueError):
            continue
        if close > 0:
            artifact_closes[code] = close
    if not artifact_closes:
        return {"status": "unavailable", "reason": "artifact_no_close", "target_date": chosen}

    try:
        conn = sqlite3.connect(str(ledger_db))
    except Exception as exc:  # noqa: BLE001 - 台账不可读时降级
        return {"status": "unavailable", "reason": f"ledger_unreadable: {exc}", "target_date": chosen}
    try:
        ledger_closes = _latest_ledger_closes(conn, chosen)
    except Exception as exc:  # noqa: BLE001 - 查询失败时降级
        return {"status": "unavailable", "reason": f"ledger_query_failed: {exc}", "target_date": chosen}
    finally:
        conn.close()

    common = sorted(set(artifact_closes) & set(ledger_closes))
    if not common:
        return {
            "status": "unavailable",
            "reason": "no_overlap",
            "target_date": chosen,
            "artifact_count": len(artifact_closes),
            "ledger_count": len(ledger_closes),
        }

    mismatches: List[Tuple[float, str, float, float]] = []
    all_devs: List[float] = []
    for code in common:
        a, b = ledger_closes[code], artifact_closes[code]
        dev = abs(b - a) / a * 100.0
        all_devs.append(dev)
        if dev > rel_tol:
            mismatches.append((dev, code, a, b))
    mismatches.sort(reverse=True)

    total = len(common)
    mismatch_rate = len(mismatches) / total * 100.0
    return {
        "status": "ok",
        "target_date": chosen,
        "artifact_count": len(artifact_closes),
        "ledger_count": len(ledger_closes),
        "overlap_count": total,
        "mismatch_count": len(mismatches),
        "mismatch_rate_pct": round(mismatch_rate, 3),
        "median_abs_dev_pct": round(statistics.median(all_devs), 4) if all_devs else None,
        "max_abs_dev_pct": round(max(all_devs), 4) if all_devs else None,
        "top_mismatches": [
            {"code": code, "ledger_close": round(a, 4), "artifact_close": round(b, 4),
             "dev_pct": round(dev, 4)}
            for dev, code, a, b in mismatches[:10]
        ],
        "rel_tol_pct": rel_tol,
        "generated_at": str(payload.get("generated_at") or ""),
    }


#: 方向口径默认窗口与阈值。50% 为随机基线（高于它才算方向有信息）。
DEFAULT_DIRECTION_START = "2026-11-16"
DEFAULT_DIRECTION_END = "2026-12-14"
DEFAULT_MIN_HIT_PCT = 50.0
#: 死区阈值扫描档位（%），与 _GRADE_FLAT_PCT=0.05 同量纲。
_DIRECTION_SWEEP = (0.0, 0.05, 0.1, 0.2, 0.3, 0.5, 1.0)


def _direction_rows(conn: sqlite3.Connection, start: str, end: str) -> List[Dict[str, Any]]:
    """读已回填样本，返回逐行 (日, 预测幅度%, 实际幅度%, 生产方向, prob_source)。"""
    rows = conn.execute(
        """
        SELECT substr(target_date,1,10) AS d, anchor_close, pred_close,
               actual_close, pred_direction, prob_source
        FROM next_day_forecasts
        WHERE actual_close IS NOT NULL AND anchor_close > 0 AND pred_close > 0
          AND substr(target_date,1,10) >= ? AND substr(target_date,1,10) < ?
          AND LOWER(COALESCE(engine_tier,'')) <> 'listing-prior'
        """,
        (start, end),
    ).fetchall()
    out: List[Dict[str, Any]] = []
    for d, anchor, pred, actual, pdir, src in rows:
        try:
            x = (float(pred) - float(anchor)) / float(anchor) * 100.0
            y = (float(actual) - float(anchor)) / float(anchor) * 100.0
        except (TypeError, ValueError, ZeroDivisionError):
            continue
        out.append({"d": str(d), "x": x, "y": y,
                    "pdir": str(pdir or ""), "src": str(src or "na")})
    return out


def check_direction_caliber(
    *,
    ledger_db: Path,
    start_date: str = DEFAULT_DIRECTION_START,
    end_date: str = DEFAULT_DIRECTION_END,
    min_hit_pct: float = DEFAULT_MIN_HIT_PCT,
) -> Dict[str, Any]:
    """复核方向命中率口径：原始 close 硬判 vs 消费生产 ``pred_direction`` 死区。

    只读；任何输入异常返回 ``status="unavailable"``，不抛异常。返回字典可直接 json.dumps。
    """
    try:
        conn = sqlite3.connect(str(ledger_db))
    except Exception as exc:  # noqa: BLE001 - 台账不可读时降级
        return {"status": "unavailable", "reason": f"ledger_unreadable: {exc}"}
    try:
        recs = _direction_rows(conn, start_date, end_date)
    except Exception as exc:  # noqa: BLE001 - 查询失败时降级
        return {"status": "unavailable", "reason": f"ledger_query_failed: {exc}"}
    finally:
        conn.close()
    if not recs:
        return {"status": "unavailable", "reason": "no_backfilled_samples",
                "window": {"start": start_date, "end": end_date}}

    def _hit(r: Dict[str, Any]) -> bool:
        return r["x"] * r["y"] > 0

    n = len(recs)
    base_hits = sum(1 for r in recs if _hit(r))
    base = 100.0 * base_hits / n

    # 生产口径：消费 pred_direction，仅 up/down 参与方向判定（flat 为"方向不可用"）
    prod = [r for r in recs if r["pdir"] in ("up", "down")]
    flat = [r for r in recs if r["pdir"] == "flat"]
    prod_rate = 100.0 * sum(1 for r in prod if _hit(r)) / len(prod) if prod else None
    flat_rate = 100.0 * sum(1 for r in flat if _hit(r)) / len(flat) if flat else None

    # 逐日稳定性：生产口径相对同日原始口径的差（pp）
    by_day: Dict[str, List[Dict[str, Any]]] = {}
    for r in recs:
        by_day.setdefault(r["d"], []).append(r)
    diffs: List[float] = []
    daily: List[Dict[str, Any]] = []
    for d in sorted(by_day):
        group = by_day[d]
        b = 100.0 * sum(1 for r in group if _hit(r)) / len(group)
        p = [r for r in group if r["pdir"] in ("up", "down")]
        pr = 100.0 * sum(1 for r in p if _hit(r)) / len(p) if p else None
        if pr is not None:
            diffs.append(pr - b)
        daily.append({"date": d, "n": len(group), "close_hard_pct": round(b, 2),
                      "production_pct": round(pr, 2) if pr is not None else None})

    # 死区阈值扫描（用 pred_close 幅度做门槛，检验现有 0.05% 是否已近最优）
    sweep: List[Dict[str, Any]] = []
    for t in _DIRECTION_SWEEP:
        sub = [r for r in recs if abs(r["x"]) > t]
        if not sub:
            continue
        sweep.append({"deadzone_pct": t, "n": len(sub),
                      "coverage_pct": round(100.0 * len(sub) / n, 2),
                      "hit_pct": round(100.0 * sum(1 for r in sub if _hit(r)) / len(sub), 2)})

    # 分档：按 prob_source 给出生产口径命中率（识别哪档方向真正可用）
    by_src: Dict[str, List[Dict[str, Any]]] = {}
    for r in recs:
        by_src.setdefault(r["src"], []).append(r)
    sources: List[Dict[str, Any]] = []
    for src, group in sorted(by_src.items()):
        p = [r for r in group if r["pdir"] in ("up", "down")]
        sources.append({
            "prob_source": src, "n": len(group),
            "close_hard_pct": round(100.0 * sum(1 for r in group if _hit(r)) / len(group), 2),
            "production_pct": round(100.0 * sum(1 for r in p if _hit(r)) / len(p), 2) if p else None,
            "production_coverage_pct": round(100.0 * len(p) / len(group), 2),
        })

    better = sum(1 for z in diffs if z > 0)
    return {
        "status": "ok",
        "window": {"start": start_date, "end": end_date},
        "sample_count": n,
        "close_hard_hit_pct": round(base, 2),
        "production_hit_pct": round(prod_rate, 2) if prod_rate is not None else None,
        "production_sample_count": len(prod),
        "production_coverage_pct": round(100.0 * len(prod) / n, 2),
        "flat_excluded_count": len(flat),
        "flat_hard_hit_pct": round(flat_rate, 2) if flat_rate is not None else None,
        "improvement_pp": round(prod_rate - base, 2) if prod_rate is not None else None,
        "days_better": better,
        "days_total": len(diffs),
        "day_diff_range_pct": [round(min(diffs), 2), round(max(diffs), 2)] if diffs else None,
        "deadzone_sweep": sweep,
        "by_prob_source": sources,
        "daily": daily,
        "min_hit_pct": float(min_hit_pct),
        "meets_random_baseline": bool(prod_rate is not None and prod_rate >= 50.0),
    }


#: 口径留痕字段（产物顶层若缺失，则两批次是否同配置无法自动核验）。
_CALIBER_KEYS = ("params", "params_json", "band_mode", "close_mode",
                 "close_blend_k", "grade_flat_pct", "shrink", "floor_pct")


def check_params_trace(
    *, ledger_db: Path, artifact_json: Path, target_date: Optional[str] = None
) -> Dict[str, Any]:
    """批次口径留痕可观测性（只读，2026-12-14 五轮打磨）。

    「计算逻辑口径一致」长期停在"部分"的原因不是计算错误：台账每行带
    ``params_json``（BAND_MODE / CLOSE_MODE / 地板等），而全量产物顶层只有
    ``generated_at/status/assessment/coverage`` 等运营字段、**无口径留痕**，
    因此两批次是否同配置只能靠人工比对。本模式把该缺口固化为可复跑观测，
    不改写任何产物或台账。
    """
    try:
        payload = json.loads(Path(artifact_json).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"status": "unavailable", "reason": f"artifact_unreadable: {exc}"}
    if not isinstance(payload, dict):
        return {"status": "unavailable", "reason": "artifact_not_object"}
    top_keys = sorted(str(k) for k in payload.keys())
    found = [k for k in _CALIBER_KEYS if k in payload]
    date = (target_date or "").strip()
    if not date:
        cov = payload.get("coverage") or {}
        tds = cov.get("target_dates") or {}
        date = max(tds) if tds else ""
    try:
        conn = sqlite3.connect(str(ledger_db))
        conn.row_factory = sqlite3.Row
        try:
            where = "target_date LIKE ?" if date else "1=1"
            args = (f"{date}%",) if date else ()
            row = conn.execute(
                "SELECT COUNT(*) tot, "
                "SUM(CASE WHEN params_json IS NOT NULL AND params_json != '' THEN 1 ELSE 0 END) traced "
                f"FROM next_day_forecasts WHERE {where}", args).fetchone()
            tot = int(row["tot"] or 0)
            traced = int(row["traced"] or 0)
            sample = conn.execute(
                "SELECT params_json FROM next_day_forecasts "
                f"WHERE params_json IS NOT NULL AND params_json != '' AND {where} "
                "LIMIT 1", args).fetchone()
        finally:
            conn.close()
    except (sqlite3.Error, OSError) as exc:
        return {"status": "unavailable", "reason": f"ledger_unreadable: {exc}"}
    params = {}
    if sample and sample["params_json"]:
        try:
            parsed = json.loads(sample["params_json"])
            if isinstance(parsed, dict):
                params = {str(k): str(v) for k, v in parsed.items() if not k.startswith("_")}
        except (TypeError, ValueError):
            params = {}
    return {
        "status": "ok", "target_date": date,
        "artifact_top_keys": top_keys,
        "artifact_caliber_keys": found,
        "artifact_has_caliber_trace": bool(found),
        "ledger_rows": tot, "ledger_traced_rows": traced,
        "ledger_params_coverage_pct": round(100.0 * traced / tot, 3) if tot else None,
        "ledger_params": params,
        "auto_verifiable": bool(found) and traced > 0,
    }


def _main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="四价收盘口径一致性守卫（只读观测）")
    ap.add_argument("--ledger-db", default="", help="台账 sqlite 路径（默认 data/kronos_next_day_ledger.db）")
    ap.add_argument("--artifact", default="", help="全量产物 json 路径（默认走 next_day_four_price_all.data_path）")
    ap.add_argument("--target-date", default="", help="目标日 YYYY-MM-DD（默认取产物最大目标日）")
    ap.add_argument("--max-mismatch-pct", type=float, default=DEFAULT_MAX_MISMATCH_PCT,
                    help=f"不一致率阈值 %%（默认 {DEFAULT_MAX_MISMATCH_PCT}）")
    ap.add_argument("--rel-tol-pct", type=float, default=DEFAULT_REL_TOL_PCT,
                    help=f"单只偏差容差 %%（默认 {DEFAULT_REL_TOL_PCT}）")
    ap.add_argument("--strict", action="store_true", help="超阈值时返回退出码 2（默认只报告、返回 0）")
    ap.add_argument("--direction", action="store_true", help="切换为方向命中率口径复核模式（只读台账）")
    ap.add_argument("--params", action="store_true",
                    help="切换为批次口径留痕可观测性模式（只读；产物无留痕时 --strict 返回 2）")
    ap.add_argument("--start-date", default=DEFAULT_DIRECTION_START, help="方向模式窗口起（含）")
    ap.add_argument("--end-date", default=DEFAULT_DIRECTION_END, help="方向模式窗口止（不含）")
    ap.add_argument("--min-hit-pct", type=float, default=DEFAULT_MIN_HIT_PCT,
                    help=f"生产口径命中率下限 %%（默认 {DEFAULT_MIN_HIT_PCT}，随机基线）")
    args = ap.parse_args(argv)

    ledger_db = Path(args.ledger_db) if args.ledger_db else _default_ledger_path()

    # 批次留痕模式：只报告口径可核验性；strict 时产物缺留痕返回 2（观测项，默认不阻断）
    if args.params:
        artifact = Path(args.artifact) if args.artifact else _default_artifact_path()
        result = check_params_trace(
            ledger_db=ledger_db, artifact_json=artifact,
            target_date=args.target_date or None,
        )
        print(json.dumps(result, ensure_ascii=False))
        if result.get("status") == "ok" and not result["artifact_has_caliber_trace"] and args.strict:
            print("[guard] 全量产物顶层无口径留痕，两批次是否同配置无法自动核验", file=sys.stderr)
            return 2
        return 0

    # 方向模式：只依赖台账，输出口径归因；默认只报告，strict 时低于下限才返回 2
    if args.direction:
        result = check_direction_caliber(
            ledger_db=ledger_db,
            start_date=args.start_date,
            end_date=args.end_date,
            min_hit_pct=args.min_hit_pct,
        )
        print(json.dumps(result, ensure_ascii=False))
        if result.get("status") != "ok":
            return 0
        rate = result.get("production_hit_pct")
        if rate is not None and rate < float(args.min_hit_pct) and args.strict:
            print(
                f"[guard] 生产方向口径命中率 {rate}% < 下限 {args.min_hit_pct}%"
                f"（窗口 {args.start_date}~{args.end_date}）",
                file=sys.stderr,
            )
            return 2
        return 0

    artifact = Path(args.artifact) if args.artifact else _default_artifact_path()
    result = compare_calibers(
        ledger_db=ledger_db,
        artifact_json=artifact,
        target_date=args.target_date or None,
        rel_tol_pct=args.rel_tol_pct,
    )
    print(json.dumps(result, ensure_ascii=False))

    if result.get("status") != "ok":
        return 0  # 观测项：数据不可用时只报告，不阻断
    over = result["mismatch_rate_pct"] > max(0.0, float(args.max_mismatch_pct))
    if over and args.strict:
        print(
            f"[guard] 口径不一致率 {result['mismatch_rate_pct']}% > "
            f"阈值 {args.max_mismatch_pct}%（目标日 {result['target_date']}）",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
