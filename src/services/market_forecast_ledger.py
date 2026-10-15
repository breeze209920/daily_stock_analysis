# -*- coding: utf-8 -*-
"""次日大盘预报的留存台账：把「当时到底预测了什么」固化下来，事后核对与校准。

为什么要这个台账（2026-10-15）
    次日大盘预报服务（``market_weather_forecast_service``）会给出 ``direction.probabilities``
    （上涨/震荡/下跌概率），而个股的「市场条件概率」正要拿它当先验。但实测该先验**极端且
    没有历史记录**（当天给出 up=4.3%，composite −0.27）——不可校准、不可追责。
    没有落库，任何「这个先验准不准」的判断都只能靠印象，这正是此前把整个概率链路误判成
    「模型没本事」的原因。本模块只做三件事：**首次留存（不可改）→ 事后回填真实 → 汇总**。

口径
    - 记录：``target_trade_date`` 唯一，重复生成同一目标日不覆盖（保留「当时给了什么」）；
    - 核对：目标交易日的**等权全市场**真实表现（与预报服务 ``collect_market_history``
      同一份数据源，避免口径漂移）——``actual_avg_pct``（等权平均涨跌幅）、
      ``actual_up_ratio``（上涨家数占比）；
    - 三分类判定（审计口径，可用参数覆盖）：``|avg_pct| ≤ 0.3%`` 记 flat，其余按符号。

环境变量
    ``MARKET_FORECAST_LEDGER``      是否留存（默认 1）
    ``MARKET_FORECAST_LEDGER_PATH`` 台账路径（默认 data/market_forecast_ledger.db）
    ``MARKET_FORECAST_LEDGER_DAYS`` 保留天数（默认 90）
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_FLAT_BAND_PCT = 0.3

_SCHEMA = """
CREATE TABLE IF NOT EXISTS market_forecasts (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    target_trade_date   TEXT    NOT NULL UNIQUE,
    anchor_trade_date   TEXT,
    predicted_at        TEXT    NOT NULL,
    schema_version      TEXT,
    status              TEXT,
    label               TEXT,
    prob_up             REAL,
    prob_flat           REAL,
    prob_down           REAL,
    composite_score     REAL,
    confidence          TEXT,
    confidence_score    REAL,
    expected_range_pct  REAL,
    completeness        REAL,
    missing_dimensions  TEXT,
    dimension_scores    TEXT,
    actual_avg_pct      REAL,
    actual_up_ratio     REAL,
    actual_stock_count  INTEGER,
    verified_at         TEXT,
    unavailable_reason  TEXT,
    created_at          TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mktf_target ON market_forecasts(target_trade_date);
"""


def is_enabled() -> bool:
    raw = os.getenv("MARKET_FORECAST_LEDGER")
    if raw is None or str(raw).strip() == "":
        return True
    return str(raw).strip().lower() not in ("0", "false", "no", "off")


def _ledger_path() -> Path:
    override = os.getenv("MARKET_FORECAST_LEDGER_PATH")
    if override:
        return Path(override)
    here = Path(__file__).resolve()
    return here.parents[2] / "data" / "market_forecast_ledger.db"


def _keep_days() -> int:
    try:
        return max(7, int(os.getenv("MARKET_FORECAST_LEDGER_DAYS", "90") or 90))
    except (TypeError, ValueError):
        return 90


def _connect() -> sqlite3.Connection:
    path = _ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


def _round(value: Any, digits: int = 4) -> Optional[float]:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if out != out:  # NaN
        return None
    return round(out, digits)


def record_forecast(forecast: Dict[str, Any], *, now: Any = None) -> bool:
    """留存一条大盘预报（按目标交易日幂等；重复生成不覆盖）。返回是否实际写入。"""
    if not is_enabled() or not isinstance(forecast, dict):
        return False
    target = str(forecast.get("target_trade_date") or "").strip()
    anchor = str(forecast.get("anchor_trade_date") or "").strip() or None
    if not target:
        return False

    direction = forecast.get("direction") or {}
    probs = direction.get("probabilities") or {}
    volatility = forecast.get("volatility") or {}
    support = forecast.get("data_support") or {}
    dimensions = [
        {"key": d.get("key"), "score": _round(d.get("score"), 4), "label": d.get("label")}
        for d in (forecast.get("dimensions") or [])
    ]
    stamp = (
        now.isoformat(timespec="seconds") if isinstance(now, datetime)
        else datetime.now().isoformat(timespec="seconds")
    )

    conn = _connect()
    try:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO market_forecasts (
                target_trade_date, anchor_trade_date, predicted_at, schema_version, status,
                label, prob_up, prob_flat, prob_down, composite_score, confidence,
                confidence_score, expected_range_pct, completeness, missing_dimensions,
                dimension_scores, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                target,
                anchor,
                stamp,
                forecast.get("schema_version"),
                forecast.get("status"),
                direction.get("label"),
                _round(probs.get("up")),
                _round(probs.get("flat")),
                _round(probs.get("down")),
                _round(direction.get("composite_score")),
                direction.get("confidence"),
                _round(direction.get("confidence_score")),
                _round(volatility.get("expected_range_pct"), 3),
                _round(support.get("completeness"), 4),
                json.dumps(support.get("missing_dimensions") or [], ensure_ascii=False),
                json.dumps(dimensions, ensure_ascii=False),
                stamp,
            ),
        )
        conn.commit()
        inserted = cur.rowcount > 0
    except Exception as exc:  # noqa: BLE001 - 留存失败不得影响预报本身
        logger.warning("[MktFL] 留存失败 %s: %s", target, exc)
        return False
    finally:
        try:
            prune(conn=conn)
        finally:
            conn.close()
    return inserted


def _market_history_map() -> Dict[str, Dict[str, float]]:
    """取等权全市场逐日真实表现（复用预报服务的采集口径，避免两处各查一遍）。"""
    from src.services.market_weather_forecast_service import (
        get_market_weather_forecast_service,
    )

    points, _source, _notes = get_market_weather_forecast_service().collect_market_history()
    out: Dict[str, Dict[str, float]] = {}
    for p in points:
        total = max(1, int(p.up_count) + int(p.down_count))
        out[str(p.trade_date)] = {
            "avg_pct": float(p.avg_pct),
            "up_ratio": round(int(p.up_count) / total, 4),
            "stock_count": int(p.stock_count),
        }
    return out


def verify_pending(*, now: Optional[date] = None) -> int:
    """回填已收盘目标交易日的真实结果（幂等：只写一次）。返回回填行数。"""
    conn = _connect()
    try:
        pending = [dict(r) for r in conn.execute(
            "SELECT id, target_trade_date FROM market_forecasts "
            "WHERE actual_avg_pct IS NULL AND unavailable_reason IS NULL "
            "ORDER BY target_trade_date DESC LIMIT 30")]
    finally:
        conn.close()
    if not pending:
        return 0

    try:
        history = _market_history_map()
    except Exception as exc:  # noqa: BLE001 - 仓库不可用就下次再核
        logger.info("[MktFL] 真实结果不可用（稍后再核）: %s", exc)
        return 0
    if not history:
        return 0

    today = (now or datetime.now().date()).isoformat()
    verified = 0
    conn = _connect()
    try:
        for row in pending:
            day = str(row["target_trade_date"])
            if day >= today:  # 目标日还没收盘
                continue
            actual = history.get(day)
            if not actual:
                continue  # 仓库还没刷新到那天
            conn.execute(
                "UPDATE market_forecasts SET actual_avg_pct = ?, actual_up_ratio = ?, "
                "actual_stock_count = ?, verified_at = ? WHERE id = ? AND actual_avg_pct IS NULL",
                (round(actual["avg_pct"], 4), actual["up_ratio"], actual["stock_count"],
                 datetime.now().isoformat(timespec="seconds"), row["id"]),
            )
            verified += 1
        conn.commit()
    finally:
        conn.close()
    return verified


def prune(*, keep_days: Optional[int] = None, conn: Optional[sqlite3.Connection] = None) -> int:
    """按保留期清理老行（只删已核对或过期的）。"""
    window = _keep_days() if keep_days is None else int(keep_days)
    cutoff = (date.today() - timedelta(days=window)).isoformat()
    owns = conn is None
    conn = conn or _connect()
    try:
        cur = conn.execute("DELETE FROM market_forecasts WHERE target_trade_date < ?", (cutoff,))
        if owns:
            conn.commit()
        return cur.rowcount or 0
    finally:
        if owns:
            conn.close()


def _grade(avg_pct: Optional[float], band: float = _FLAT_BAND_PCT) -> Optional[str]:
    if avg_pct is None:
        return None
    if avg_pct > band:
        return "up"
    if avg_pct < -band:
        return "down"
    return "flat"


def list_recent(*, days: Optional[int] = None, limit: int = 200) -> List[Dict[str, Any]]:
    """按时间倒序列出留存记录（含真实值与三分类判定）。"""
    window = _keep_days() if days is None else int(days)
    cutoff = (date.today() - timedelta(days=window)).isoformat()
    conn = _connect()
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM market_forecasts WHERE target_trade_date >= ? "
            "ORDER BY target_trade_date DESC LIMIT ?", (cutoff, int(limit)))]
    finally:
        conn.close()
    for r in rows:
        r["actual_label"] = _grade(r.get("actual_avg_pct"))
    return rows


def stats(*, days: Optional[int] = None) -> Dict[str, Any]:
    """已核对记录的汇总：三分类命中、概率 Brier（相对基准率）、先验-宽度相关性所需字段。"""
    rows = [r for r in list_recent(days=days, limit=500) if r.get("actual_label")]
    if not rows:
        return {"verified": 0, "pending": len(list_recent(days=days, limit=500))}

    hit = sum(1 for r in rows if r.get("label") == r.get("actual_label"))
    brier = 0.0
    counts = {"up": 0, "flat": 0, "down": 0}
    for r in rows:
        actual = r["actual_label"]
        counts[actual] = counts.get(actual, 0) + 1
        for key, prob in (("up", r.get("prob_up")), ("flat", r.get("prob_flat")),
                          ("down", r.get("prob_down"))):
            p = float(prob or 0.0)
            brier += (p - (1.0 if key == actual else 0.0)) ** 2
    brier /= max(1, len(rows))
    # 基准率口径的对照：用「已实现比例」当常数预测
    total = sum(counts.values()) or 1
    base_brier = 0.0
    for r in rows:
        for key in ("up", "flat", "down"):
            p = counts.get(key, 0) / total
            base_brier += (p - (1.0 if key == r["actual_label"] else 0.0)) ** 2
    base_brier /= max(1, len(rows))
    return {
        "verified": len(rows),
        "pending": len(list_recent(days=days, limit=500)) - len(rows),
        "direction_hit_rate_pct": round(hit / len(rows) * 100.0, 2),
        "brier": round(brier, 4),
        "base_brier": round(base_brier, 4),
        "brier_skill_vs_base": round(1 - brier / base_brier, 4) if base_brier else None,
        "actual_counts": counts,
        "up_ratio_mean": round(
            sum(float(r.get("actual_up_ratio") or 0.0) for r in rows) / len(rows), 4),
        "prior_up_mean": round(sum(float(r.get("prob_up") or 0.0) for r in rows) / len(rows), 4),
    }
