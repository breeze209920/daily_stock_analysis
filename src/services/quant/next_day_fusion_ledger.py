# -*- coding: utf-8 -*-
"""次日融合台账（独立 SQLite，不触碰现有 OHLC 台账）。

目的：把融合的**每一层输入与输出**按 (股票, 目标日) 首次留存，供三天后
三线对比回测：

    模型原始 (model_raw_*)  vs  旧校准 (calibrated_*)  vs  融合 (fused_*)

设计原则与 OHLC 台账一致：

1. 独立文件 ``data/kronos_next_day_fusion.db``，不与主库耦合；
2. 首次留存不可修改：``UNIQUE(stock_code, target_date)`` + INSERT OR IGNORE；
3. 目标交易日收盘后回填实际四价，只写一次；
4. 只新增、不改写既有字段语义。

⚠️ 重要（勿删）：本台账是融合方案唯一的逐样本历史凭证；三层字段必须同时保留。
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("KronosNextDayFusionLedger")

_KEEP_DAYS = int(os.getenv("KRONOS_NEXT_DAY_FUSION_LEDGER_DAYS", "14") or 14)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS next_day_fusion (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    stock_code    TEXT    NOT NULL,
    stock_name    TEXT,
    as_of_date    TEXT    NOT NULL,
    target_date   TEXT    NOT NULL,
    predicted_at  TEXT    NOT NULL,
    source        TEXT,
    prev_close    REAL,
    model_raw_open REAL, model_raw_high REAL, model_raw_low REAL, model_raw_close REAL,
    calibrated_open REAL, calibrated_high REAL, calibrated_low REAL, calibrated_close REAL,
    comprehensive_score REAL,
    comprehensive_coverage REAL,
    comprehensive_confidence TEXT,
    comprehensive_gate REAL,
    comprehensive_support REAL,
    hard_vetoes   TEXT,
    news_impact   REAL,
    news_count    INTEGER,
    combined_support REAL,
    adjust_pct    REAL,
    atr_pct       REAL,
    fused_open    REAL, fused_high REAL, fused_low REAL, fused_close REAL,
    actual_open   REAL, actual_high REAL, actual_low REAL, actual_close REAL,
    dev_fused_close_pct REAL,
    dev_model_raw_close_pct REAL,
    dev_calibrated_close_pct REAL,
    verified_at   TEXT,
    created_at    TEXT    NOT NULL,
    UNIQUE(stock_code, target_date)
);
CREATE INDEX IF NOT EXISTS idx_ndf_as_of ON next_day_fusion(as_of_date);
"""


def _ledger_path() -> Path:
    override = os.getenv("KRONOS_NEXT_DAY_FUSION_LEDGER_PATH")
    if override:
        return Path(override)
    here = Path(__file__).resolve()
    return here.parents[3] / "data" / "kronos_next_day_fusion.db"


def _connect() -> sqlite3.Connection:
    path = _ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(_SCHEMA)
    return conn


def _round(value: Any, digits: int = 3) -> Optional[float]:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if f != f:
        return None
    return round(f, digits)


def record_fusion(
    *,
    stock_code: str,
    stock_name: Optional[str],
    prediction: Dict[str, Any],
    market: Optional[float] = None,
    news: Optional[Dict[str, Any]] = None,
    market_support: Optional[float] = None,
    news_impact: Optional[float] = None,
    fused: Optional[Dict[str, Any]] = None,
) -> bool:
    """留存一条融合记录；同一 (股票, 目标日) 只保留首条，绝不覆盖。"""
    code = str(stock_code or "").strip().upper()
    target = str((prediction or {}).get("target_date") or "")[:10]
    as_of = str((prediction or {}).get("as_of_date") or "")[:10]
    if not code or not target or not as_of:
        return False

    market_payload = prediction.get("fusion", {}).get("market") if isinstance(prediction.get("fusion"), dict) else None
    news_payload = prediction.get("fusion", {}).get("news") if isinstance(prediction.get("fusion"), dict) else None
    fusion_payload = prediction.get("fusion") if isinstance(prediction.get("fusion"), dict) else {}
    market = market if market is not None else market_payload
    news = news if news is not None else news_payload
    fused = fused if fused is not None else fusion_payload

    now = datetime.now().isoformat(timespec="seconds")
    prev_close = _round(prediction.get("prev_close"))
    row = (
        code,
        stock_name,
        as_of,
        target,
        now,
        prediction.get("source"),
        prev_close,
        _round(prediction.get("model_raw_open")),
        _round(prediction.get("model_raw_high")),
        _round(prediction.get("model_raw_low")),
        _round(prediction.get("model_raw_close")),
        _round(prediction.get("calibrated_open")),
        _round(prediction.get("calibrated_high")),
        _round(prediction.get("calibrated_low")),
        _round(prediction.get("calibrated_close")),
        _round((market or {}).get("score"), 2),
        _round((market or {}).get("coverage"), 4),
        str((market or {}).get("confidence") or "") or None,
        _round((market or {}).get("gate"), 4),
        _round((market or {}).get("gated_support", (market or {}).get("support")), 4),
        json.dumps((market or {}).get("hard_vetoes") or [], ensure_ascii=False),
        _round((news or {}).get("impact"), 4),
        int((news or {}).get("news_count") or 0),
        _round(fusion_payload.get("combined_support"), 4),
        _round(fusion_payload.get("adjust_pct"), 3),
        _round(fusion_payload.get("atr_pct"), 3),
        _round(prediction.get("open")),
        _round(prediction.get("high")),
        _round(prediction.get("low")),
        _round(prediction.get("close")),
        now,
    )
    conn = _connect()
    try:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO next_day_fusion (
                stock_code, stock_name, as_of_date, target_date, predicted_at, source,
                prev_close,
                model_raw_open, model_raw_high, model_raw_low, model_raw_close,
                calibrated_open, calibrated_high, calibrated_low, calibrated_close,
                comprehensive_score, comprehensive_coverage, comprehensive_confidence,
                comprehensive_gate, comprehensive_support, hard_vetoes,
                news_impact, news_count,
                combined_support, adjust_pct, atr_pct,
                fused_open, fused_high, fused_low, fused_close,
                created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            row,
        )
        conn.commit()
        inserted = cur.rowcount > 0
    finally:
        prune(conn=conn)
        conn.close()
    return inserted


def _load_actual(code: str, target_day: str) -> Optional[Dict[str, float]]:
    """复用 OHLC 台账的真实四价读取（仓库 daily_bars）。"""
    try:
        from src.services.kronos.next_day_ledger import _load_actual as load_actual

        return load_actual(code, target_day)
    except Exception:  # noqa: BLE001
        return None


def verify_pending(*, limit: int = 2000) -> int:
    conn = _connect()
    filled = 0
    try:
        rows = conn.execute(
            "SELECT * FROM next_day_fusion WHERE actual_close IS NULL ORDER BY target_date DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        for r in rows:
            act = _load_actual(r["stock_code"], r["target_date"])
            if not act or not act.get("close"):
                continue

            def _dev(pred: Optional[float], actual: Optional[float]) -> Optional[float]:
                if pred is None or not actual:
                    return None
                return round((float(pred) - float(actual)) / float(actual) * 100.0, 3)

            cur = conn.execute(
                """
                UPDATE next_day_fusion SET
                    actual_open = ?, actual_high = ?, actual_low = ?, actual_close = ?,
                    dev_fused_close_pct = ?,
                    dev_model_raw_close_pct = ?,
                    dev_calibrated_close_pct = ?,
                    verified_at = ?
                WHERE id = ? AND actual_close IS NULL
                """,
                (
                    act.get("open"), act.get("high"), act.get("low"), act.get("close"),
                    _dev(r["fused_close"], act.get("close")),
                    _dev(r["model_raw_close"], act.get("close")),
                    _dev(r["calibrated_close"], act.get("close")),
                    datetime.now().isoformat(timespec="seconds"),
                    r["id"],
                ),
            )
            filled += cur.rowcount or 0
        conn.commit()
    finally:
        conn.close()
    return filled


def prune(*, keep_days: Optional[int] = None, conn: Optional[sqlite3.Connection] = None) -> int:
    days = _KEEP_DAYS if keep_days is None else int(keep_days)
    if days <= 0:
        return 0
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    own = conn is None
    conn = conn or _connect()
    try:
        cur = conn.execute("DELETE FROM next_day_fusion WHERE as_of_date < ?", (cutoff,))
        conn.commit()
        return cur.rowcount or 0
    finally:
        if own:
            conn.close()


def stats(*, days: Optional[int] = None) -> Dict[str, Any]:
    """三线对比：融合 / 模型原始 / 旧校准 的逐字段 MAPE 与 ≤1% 命中率。"""
    days = _KEEP_DAYS if days is None else int(days)
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    conn = _connect()
    try:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM next_day_fusion WHERE as_of_date >= ? AND actual_close IS NOT NULL",
                (cutoff,),
            ).fetchall()
        ]
    finally:
        conn.close()
    if not rows:
        return {"verified": 0, "lines": {}}

    def _line(pred_key: str) -> Dict[str, Any]:
        vals = [abs(float(r[pred_key]) / float(r["actual_close"]) - 1.0) * 100.0
                for r in rows if r.get(pred_key) is not None and r.get("actual_close")]
        if not vals:
            return {"n": 0}
        return {
            "n": len(vals),
            "mape_mean_pct": round(sum(vals) / len(vals), 3),
            "hit_1pct": round(sum(1 for v in vals if v <= 1.0) / len(vals) * 100.0, 2),
        }

    return {
        "verified": len(rows),
        "lines": {
            "fused": _line("fused_close"),
            "model_raw": _line("model_raw_close"),
            "calibrated": _line("calibrated_close"),
        },
    }


def display_by_target(*, days: Optional[int] = None) -> Dict[str, Dict[str, Any]]:
    """展示口径四价（融合后、已按涨跌停裁剪），键为 ``"CODE|target_date"``。

    面板/卡片显示的就是这一套；次日预测台账据此把「留存」对齐到「展示」，
    同时继续保留 ``model_raw_*`` / ``calibrated_*`` 做三线对照。

    同时透出 ``source``（该条融合预测的口径：panel = Kronos 面板 / engine = 本地引擎），
    供台账把「基准口径」标注清楚，而不是只知道它来自融合台账。
    """
    days = _KEEP_DAYS if days is None else int(days)
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    conn = _connect()
    try:
        rows = conn.execute(
            """
            SELECT stock_code, target_date, source,
                   fused_open, fused_high, fused_low, fused_close
            FROM next_day_fusion
            WHERE as_of_date >= ? AND fused_close IS NOT NULL
            """,
            (cutoff,),
        ).fetchall()
    finally:
        conn.close()
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        code = str(r["stock_code"]).strip().upper().split(".")[0]
        out[f"{code}|{str(r['target_date'])[:10]}"] = {
            "open": r["fused_open"],
            "high": r["fused_high"],
            "low": r["fused_low"],
            "close": r["fused_close"],
            "source": r["source"],
        }
    return out


def list_recent(*, days: Optional[int] = None, code: Optional[str] = None, limit: int = 500) -> List[Dict[str, Any]]:
    days = _KEEP_DAYS if days is None else int(days)
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    sql = "SELECT * FROM next_day_fusion WHERE as_of_date >= ?"
    params: List[Any] = [cutoff]
    if code:
        sql += " AND stock_code = ?"
        params.append(str(code).strip().upper())
    sql += " ORDER BY target_date DESC, id DESC LIMIT ?"
    params.append(int(limit))
    conn = _connect()
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def _main() -> int:
    ap = argparse.ArgumentParser(description="次日融合台账")
    ap.add_argument("cmd", choices=["verify", "prune", "list", "stats"])
    ap.add_argument("--code", default="")
    ap.add_argument("--days", type=int, default=None)
    ap.add_argument("--limit", type=int, default=500)
    args = ap.parse_args()
    if args.cmd == "verify":
        print(f"回填 {verify_pending(limit=args.limit)} 条")
    elif args.cmd == "prune":
        print(f"清理 {prune(keep_days=args.days)} 条")
    elif args.cmd == "stats":
        print(json.dumps(stats(days=args.days), ensure_ascii=False, indent=2))
    else:
        for r in list_recent(days=args.days, code=args.code or None, limit=args.limit):
            print(json.dumps(r, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
