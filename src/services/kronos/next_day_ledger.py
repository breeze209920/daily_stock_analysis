# -*- coding: utf-8 -*-
"""「下一交易日预测」历史留存台账（不可修改 + 滚动保留一周 + 偏离核对）。

设计要点
--------
1. **独立 SQLite 文件**（默认 ``data/kronos_next_day_ledger.db``）：不参与主库
   SQLAlchemy 元数据与迁移，避免与服务端 107 张表耦合。
2. **不可修改**：预测字段只在首次写入时落库（``UNIQUE(stock_code, target_date)`` +
   ``INSERT OR IGNORE``）；同一标的同一目标日重复生成时**保留首条**，绝不覆盖。
   因此盘中重算不会篡改当日已留存的预测，日后核对的是「当时到底给了什么」。
3. **滚动保留一周**：写入后自动清理 ``as_of_date`` 早于 N 天（默认 7）的行。
4. **偏离核对**：目标交易日收盘后，从本地仓库 ``warehouse.duckdb`` 回填真实
   OHLC，并计算逐字段偏离（预测−实际）/实际×100，指出偏离最大的字段。
   回填只写 ``actual_*``/``dev_*``，且只在该列尚为空时写一次（二次校验不覆盖）。
5. **诊断模式不写库**：``KRONOS_NEXT_DAY_LEDGER_DISABLE_WRITE=1`` 时 ``record_forecast``
   直接跳过写入。复现类排查（例如 monkeypatch 历史数据后重跑 ``forecast_klines``）
   必须打开该开关，否则会把不可能在线上出现的记录混进生产留存、污染回测统计。

CLI（便于日后核对与调参）::

    .venv/bin/python -m src.services.kronos.next_day_ledger verify
    .venv/bin/python -m src.services.kronos.next_day_ledger list --code 600641
    .venv/bin/python -m src.services.kronos.next_day_ledger stats --days 7
    .venv/bin/python -m src.services.kronos.next_day_ledger export --days 7
    .venv/bin/python -m src.services.kronos.next_day_ledger backtest
    .venv/bin/python -m src.services.kronos.next_day_ledger prune

注意：台账按设计**不可修改**，模块刻意不提供删除接口。确需清理误写入的记录时，
请走显式的人工 SQL（见文档说明），不要为此新增对外删除 API。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

logger = logging.getLogger("KronosNextDayLedger")

# 保留天数（「最多一周」）与台账文件路径，均可用环境变量覆盖。
_LEDGER_KEEP_DAYS = int(os.getenv("KRONOS_NEXT_DAY_LEDGER_DAYS", "7") or 7)

# ── 收盘后自动回测的定级阈值（收盘价相对偏离绝对值，%）───────────────────────
# 精准 / 标准 / 偏离 / 错误 四档；方向反转（预测涨实际跌，或反之）一律判「错误」。
# 阈值取自实盘精度基线：验收 MAPE ≈ 2.2%，故 1% 内算精准、2.5% 内算标准。
_GRADE_EXACT_PCT = float(os.getenv("KRONOS_NEXT_DAY_GRADE_EXACT_PCT", "1.0") or 1.0)
_GRADE_NORMAL_PCT = float(os.getenv("KRONOS_NEXT_DAY_GRADE_NORMAL_PCT", "2.5") or 2.5)
_GRADE_DEVIATED_PCT = float(os.getenv("KRONOS_NEXT_DAY_GRADE_DEVIATED_PCT", "5.0") or 5.0)

# 自动回测窗口：仓库在 15:35 增量刷新、18:30 重试，故默认 18:40 之后跑。
_BACKTEST_START_MINUTE = int(os.getenv("KRONOS_NEXT_DAY_BACKTEST_START_MINUTE", "1120") or 1120)
_BACKTEST_INTERVAL_SECONDS = int(os.getenv("KRONOS_NEXT_DAY_BACKTEST_INTERVAL_SECONDS", "300") or 300)

# ⚠️ 重要（勿删）：pred_* / raw_* / model_raw_* / calibrated 系列字段是三层归因的
# 唯一历史凭证（旧校准口径 + 真实模型原始值）。融合方案只新增字段，不得删除或改名。
_SCHEMA = """
CREATE TABLE IF NOT EXISTS next_day_forecasts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    stock_code    TEXT    NOT NULL,
    stock_name    TEXT,
    as_of_date    TEXT    NOT NULL,   -- 数据截止日（预测锚点日）
    target_date   TEXT    NOT NULL,   -- 预测目标交易日
    predicted_at  TEXT    NOT NULL,   -- 预测生成时间
    market        TEXT,
    anchor_close  REAL    NOT NULL,   -- 锚点收盘（实时/收盘）
    shrink_k      REAL    NOT NULL,   -- 当时的幅度收缩系数
    pred_open     REAL, pred_high REAL, pred_low REAL, pred_close REAL,
    raw_open      REAL, raw_high  REAL, raw_low  REAL, raw_close  REAL,
    model_raw_open REAL, model_raw_high REAL, model_raw_low REAL, model_raw_close REAL,
    model_raw_physical_invalid INTEGER,
    model_raw_limit_clipped INTEGER,
    model_raw_gap_pct REAL,
    model_raw_amplitude_pct REAL,
    model_raw_first_bar_dispersion_pct REAL,
    consensus_score REAL,
    path_calibration_factor REAL,
    regime        TEXT,
    confidence    REAL,
    range_low     REAL, range_high REAL,
    range_risk    TEXT,
    engine_tier   TEXT,               -- 预测来源层级：kronos / engine(Tier2) / fallback(Tier3)
    actual_open   REAL, actual_high REAL, actual_low REAL, actual_close REAL,
    dev_open_pct  REAL, dev_high_pct REAL, dev_low_pct REAL, dev_close_pct REAL,
    dev_close_abs REAL,
    verified_at   TEXT,
    created_at    TEXT    NOT NULL,
    UNIQUE(stock_code, target_date)
);
CREATE INDEX IF NOT EXISTS idx_ndl_as_of ON next_day_forecasts(as_of_date);
CREATE TABLE IF NOT EXISTS ledger_meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def _ledger_path() -> Path:
    override = os.getenv("KRONOS_NEXT_DAY_LEDGER_PATH")
    if override:
        return Path(override)
    here = Path(__file__).resolve()
    return here.parents[3] / "data" / "kronos_next_day_ledger.db"


def _warehouse_path() -> Path:
    override = os.getenv("MARKET_QUANT_WAREHOUSE_PATH")
    if override:
        return Path(override)
    here = Path(__file__).resolve()
    return here.parents[3] / "data" / "warehouse.duckdb"


# 增量列迁移：老库升级时 CREATE TABLE IF NOT EXISTS 不会补列，这里按需 ALTER。
_MIGRATION_COLUMNS = {
    "model_raw_open": "REAL",
    "model_raw_high": "REAL",
    "model_raw_low": "REAL",
    "model_raw_close": "REAL",
    "model_raw_physical_invalid": "INTEGER",
    "model_raw_limit_clipped": "INTEGER",
    "model_raw_gap_pct": "REAL",
    "model_raw_amplitude_pct": "REAL",
    "model_raw_first_bar_dispersion_pct": "REAL",
    "consensus_score": "REAL",
    "path_calibration_factor": "REAL",
    "regime": "TEXT",
    "engine_tier": "TEXT",
}


def _ensure_columns(conn: sqlite3.Connection) -> None:
    existing = {row[1] for row in conn.execute("PRAGMA table_info(next_day_forecasts)")}
    for name, col_type in _MIGRATION_COLUMNS.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE next_day_forecasts ADD COLUMN {name} {col_type}")
    conn.commit()


def _connect() -> sqlite3.Connection:
    path = _ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(_SCHEMA)
    _ensure_columns(conn)
    return conn


def _iso_day(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        return value[:10]
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value)
    return text[:10]


def _round(value: Any, digits: int = 3) -> Optional[float]:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if f != f:  # NaN
        return None
    return round(f, digits)


def record_forecast(
    *,
    stock_code: str,
    stock_name: Optional[str],
    as_of_date: Any,
    target_date: Any,
    summary: Dict[str, Any],
    market: Optional[str] = None,
    engine_tier: str = "",
) -> bool:
    """留存一条次日预测。返回是否实际写入（重复生成同一目标日时返回 False，且不改动原记录）。"""
    if is_write_disabled():
        logger.debug("[NDL] 诊断模式（DISABLE_WRITE=1），跳过台账写入：%s", stock_code)
        return False

    code = str(stock_code or "").strip().upper()
    target = _iso_day(target_date)
    anchor_day = _iso_day(as_of_date)
    if not code or not target or not anchor_day or not summary:
        return False

    anchor_close = _round(summary.get("last_close"))
    pred_close = _round(summary.get("next_day_close"))
    if anchor_close is None or pred_close is None:
        return False

    try:
        from src.services.kronos.service import (
            NEXT_DAY_HILO_SHRINK,
            NEXT_DAY_OPEN_ANCHOR,
            NEXT_DAY_SHRINK,
        )
    except Exception:  # noqa: BLE001
        NEXT_DAY_SHRINK = NEXT_DAY_HILO_SHRINK = NEXT_DAY_OPEN_ANCHOR = 1.0

    def _raw(field: str, value: Any, fallback_k: float) -> Optional[float]:
        """优先取 service 透出的模型原始值；缺失时按 raw = anchor + (value-anchor)/k 反推。

        三个分量各有自己的系数（收盘收缩 / 高·低默认原始 / 开盘默认锚定），
        所以反推必须按分量用对应 k，不能用同一个系数。
        """
        explicit = _round(summary.get(f"next_day_raw_{field}"))
        if explicit is not None:
            return explicit
        v = _round(value)
        if v is None or fallback_k <= 0:
            return None
        return round(anchor_close + (v - anchor_close) / fallback_k, 3)

    now = datetime.now().isoformat(timespec="seconds")
    row = (
        code,
        stock_name,
        anchor_day,
        target,
        now,
        market,
        anchor_close,
        float(NEXT_DAY_SHRINK),
        _round(summary.get("next_day_open")),
        _round(summary.get("next_day_high")),
        _round(summary.get("next_day_low")),
        pred_close,
        _raw("open", summary.get("next_day_open"), float(NEXT_DAY_OPEN_ANCHOR)),
        _raw("high", summary.get("next_day_high"), float(NEXT_DAY_HILO_SHRINK)),
        _raw("low", summary.get("next_day_low"), float(NEXT_DAY_HILO_SHRINK)),
        _raw("close", summary.get("next_day_close"), float(NEXT_DAY_SHRINK)),
        _round(summary.get("next_day_model_raw_open")),
        _round(summary.get("next_day_model_raw_high")),
        _round(summary.get("next_day_model_raw_low")),
        _round(summary.get("next_day_model_raw_close")),
        (
            int(bool(summary.get("next_day_model_raw_physical_invalid")))
            if summary.get("next_day_model_raw_physical_invalid") is not None
            else None
        ),
        (
            int(bool(summary.get("next_day_model_raw_limit_clipped")))
            if summary.get("next_day_model_raw_limit_clipped") is not None
            else None
        ),
        _round(summary.get("next_day_model_raw_gap_pct"), 3),
        _round(summary.get("next_day_model_raw_amplitude_pct"), 3),
        _round(summary.get("next_day_model_raw_first_bar_dispersion_pct"), 3),
        _round(summary.get("next_day_consensus_score"), 2),
        _round(summary.get("path_calibration_factor"), 3),
        json.dumps(summary.get("next_day_regime"), ensure_ascii=False)
        if isinstance(summary.get("next_day_regime"), dict) else None,
        _round(summary.get("next_day_confidence"), 2),
        _round(summary.get("next_day_range_low")),
        _round(summary.get("next_day_range_high")),
        summary.get("next_day_range_risk"),
        (str(engine_tier).strip().lower() or None),
        now,
    )

    conn = _connect()
    try:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO next_day_forecasts (
                stock_code, stock_name, as_of_date, target_date, predicted_at, market,
                anchor_close, shrink_k,
                pred_open, pred_high, pred_low, pred_close,
                raw_open, raw_high, raw_low, raw_close,
                model_raw_open, model_raw_high, model_raw_low, model_raw_close,
                model_raw_physical_invalid, model_raw_limit_clipped,
                model_raw_gap_pct, model_raw_amplitude_pct, model_raw_first_bar_dispersion_pct,
                consensus_score, path_calibration_factor, regime,
                confidence, range_low, range_high, range_risk, engine_tier, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
    """从本地仓库读取该标的在目标交易日的真实 OHLC（只读连接，取不到返回 None）。"""
    path = _warehouse_path()
    if not path.is_file():
        return None
    try:
        import duckdb

        con = duckdb.connect(str(path), read_only=True)
        try:
            df = con.execute(
                "SELECT open, high, low, close FROM daily_bars "
                "WHERE code = ? AND CAST(trade_date AS VARCHAR) = ? LIMIT 1",
                [code, target_day],
            ).fetchdf()
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001 - 仓库被写锁占用等，留待下次
        logger.debug("[NDL] 读取仓库失败 %s %s: %s", code, target_day, exc)
        return None
    if df is None or df.empty:
        return None
    r = df.iloc[0]
    out = {k: _round(r.get(k)) for k in ("open", "high", "low", "close")}
    return out if out.get("close") else None


def verify_pending(*, limit: int = 500) -> int:
    """对尚未核对、且目标日已有真实数据的记录回填实际值与偏离。返回回填条数。

    只写 ``actual_*`` / ``dev_*`` / ``verified_at``；且仅在该行 ``actual_close IS NULL``
    时写一次 —— 二次运行为空操作，保证已核对的历史不被改写。
    """
    conn = _connect()
    filled = 0
    try:
        rows = conn.execute(
            "SELECT id, stock_code, target_date, anchor_close, pred_open, pred_high, pred_low, pred_close "
            "FROM next_day_forecasts WHERE actual_close IS NULL ORDER BY target_date DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        for r in rows:
            act = _load_actual(r["stock_code"], r["target_date"])
            if not act:
                continue
            devs = {}
            for key, col in (("open", "pred_open"), ("high", "pred_high"),
                             ("low", "pred_low"), ("close", "pred_close")):
                p, a = r[col], act.get(key)
                devs[f"dev_{key}_pct"] = (
                    round((p - a) / a * 100.0, 3) if (p is not None and a) else None
                )
            pred_close, act_close = r["pred_close"], act.get("close")
            dev_close_abs = (
                round(pred_close - act_close, 3)
                if (pred_close is not None and act_close is not None) else None
            )
            cur = conn.execute(
                """
                UPDATE next_day_forecasts SET
                    actual_open = ?, actual_high = ?, actual_low = ?, actual_close = ?,
                    dev_open_pct = ?, dev_high_pct = ?, dev_low_pct = ?, dev_close_pct = ?,
                    dev_close_abs = ?, verified_at = ?
                WHERE id = ? AND actual_close IS NULL
                """,
                (
                    act.get("open"), act.get("high"), act.get("low"), act.get("close"),
                    devs["dev_open_pct"], devs["dev_high_pct"], devs["dev_low_pct"], devs["dev_close_pct"],
                    dev_close_abs, datetime.now().isoformat(timespec="seconds"), r["id"],
                ),
            )
            filled += cur.rowcount or 0
        conn.commit()
    finally:
        conn.close()
    return filled


def prune(*, keep_days: Optional[int] = None, conn: Optional[sqlite3.Connection] = None) -> int:
    """删除 ``as_of_date`` 早于 N 天的记录（默认 7 天）。返回删除条数。"""
    days = _LEDGER_KEEP_DAYS if keep_days is None else int(keep_days)
    if days <= 0:
        return 0
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    own = conn is None
    conn = conn or _connect()
    try:
        cur = conn.execute("DELETE FROM next_day_forecasts WHERE as_of_date < ?", (cutoff,))
        conn.commit()
        return cur.rowcount or 0
    finally:
        if own:
            conn.close()


def list_recent(
    *, code: Optional[str] = None, days: Optional[int] = None, limit: int = 200
) -> List[Dict[str, Any]]:
    """按时间倒序列出留存记录（含实际值与偏离），供界面/核对使用。"""
    days = _LEDGER_KEEP_DAYS if days is None else int(days)
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    sql = "SELECT * FROM next_day_forecasts WHERE as_of_date >= ?"
    params: List[Any] = [cutoff]
    if code:
        sql += " AND stock_code = ?"
        params.append(str(code).strip().upper())
    sql += " ORDER BY target_date DESC, id DESC LIMIT ?"
    params.append(int(limit))
    conn = _connect()
    try:
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()

    # 展示口径四价（融合后）：面板/卡片显示的就是这一套，可能 ≠ 本台账留存的
    # 收缩后(pred_*)/模型原始(model_raw_*)值。这里并列透出，让「历史留存」与
    # 「当前展示」在同一行可对照，而不是让用户看到两个莫名其妙的数字。
    display = {}
    try:
        from src.services.quant.next_day_fusion_ledger import display_by_target

        display = display_by_target(days=max(days, _LEDGER_KEEP_DAYS))
    except Exception as exc:  # noqa: BLE001 - 融合台账不可用时按无展示口径处理
        logger.info("[NDL] 展示口径四价不可用: %s", exc)

    for r in rows:
        r["max_dev_field"] = _max_dev_field(r)
        r["grade"] = grade_row(r)["grade"]
        # engine_tier 列是后加的：旧行（列还不存在时写入）都来自 Kronos 主链路，
        # 这里补成 kronos，回测按来源分组时不会出现一个空的「未知」桶。
        if not r.get("engine_tier"):
            r["engine_tier"] = "kronos"
        key = f"{str(r.get('stock_code') or '').strip().upper().split('.')[0]}|{str(r.get('target_date'))[:10]}"
        shown = display.get(key)
        r["display_open"] = shown.get("open") if shown else None
        r["display_high"] = shown.get("high") if shown else None
        r["display_low"] = shown.get("low") if shown else None
        r["display_close"] = shown.get("close") if shown else None
        r["display_source"] = "fusion" if shown else None
    return rows


def _max_dev_field(row: Dict[str, Any]) -> Optional[str]:
    """指出偏离最大的字段（仅在有实际值时）。"""
    best, best_abs = None, -1.0
    for key, label in (("dev_open_pct", "开盘"), ("dev_high_pct", "最高"),
                       ("dev_low_pct", "最低"), ("dev_close_pct", "收盘")):
        v = row.get(key)
        if v is None:
            continue
        if abs(v) > best_abs:
            best, best_abs = label, abs(v)
    return best


def grade_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """给一条已核对记录定级：精准 / 标准 / 偏离 / 错误。

    - **精准**：|收盘偏离| ≤ 1.0% 且方向未反转
    - **标准**：|收盘偏离| ≤ 2.5% 且方向未反转
    - **偏离**：|收盘偏离| ≤ 5.0%
    - **错误**：|收盘偏离| > 5.0%，或方向反转（预测涨实际跌 / 预测跌实际涨）

    未核对（无实际值）返回 ``{"grade": None}``。
    """
    dev = row.get("dev_close_pct")
    if dev is None:
        return {"grade": None, "direction_ok": None, "reason": "未核对"}
    anchor = row.get("anchor_close")
    actual = row.get("actual_close")
    pred = row.get("pred_close")
    direction_ok = None
    if None not in (anchor, actual, pred) and anchor:
        p_sign = (pred - anchor) > 0
        a_sign = (actual - anchor) > 0
        if abs(actual - anchor) / anchor * 100 >= 0.2:  # 忽略平盘噪声
            direction_ok = (p_sign == a_sign)
    mag = abs(dev)
    if direction_ok is False:
        return {"grade": "错误", "direction_ok": False, "reason": "方向反转"}
    if mag <= _GRADE_EXACT_PCT:
        return {"grade": "精准", "direction_ok": direction_ok, "reason": f"|偏离|={mag:.2f}%"}
    if mag <= _GRADE_NORMAL_PCT:
        return {"grade": "标准", "direction_ok": direction_ok, "reason": f"|偏离|={mag:.2f}%"}
    if mag <= _GRADE_DEVIATED_PCT:
        return {"grade": "偏离", "direction_ok": direction_ok, "reason": f"|偏离|={mag:.2f}%"}
    return {"grade": "错误", "direction_ok": direction_ok, "reason": f"|偏离|={mag:.2f}%"}


_FIELD_DEFS = (
    ("open", "pred_open", "actual_open", "开盘"),
    ("high", "pred_high", "actual_high", "最高"),
    ("low", "pred_low", "actual_low", "最低"),
    ("close", "pred_close", "actual_close", "收盘"),
)


def _field_stats(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """逐字段精度：开/高/低/收各自的 MAPE、命中率、方向与基线。

    高/低是极值（含影线），点误差天然偏大，因此额外给出「包住率」与
    「预测带宽/实际带宽」，避免只用点精准率驱动收窄。所有指标都基于
    已核对记录（actual_* 非空），未核对样本不计入分母。
    """
    import numpy as np

    out: Dict[str, Any] = {}
    for key, pred_col, actual_col, label in _FIELD_DEFS:
        samples = [
            r for r in rows
            if r.get(pred_col) is not None and r.get(actual_col)
        ]
        n = len(samples)
        if not n:
            out[key] = {"label": label, "n": 0}
            continue
        ape = [
            abs(float(r[pred_col]) - float(r[actual_col])) / float(r[actual_col]) * 100.0
            for r in samples
        ]
        hit1 = sum(1 for x in ape if x <= 1.0)
        hit25 = sum(1 for x in ape if x <= 2.5)
        dir_n = dir_ok = 0
        for r in samples:
            anchor = r.get("anchor_close")
            if not anchor:
                continue
            actual_move = (float(r[actual_col]) - float(anchor)) / float(anchor) * 100.0
            if abs(actual_move) < 0.2:
                continue
            dir_n += 1
            if (float(r[pred_col]) - float(anchor) > 0) == (float(r[actual_col]) - float(anchor) > 0):
                dir_ok += 1
        anchor_ape = [
            abs(float(r["anchor_close"]) - float(r[actual_col])) / float(r[actual_col]) * 100.0
            for r in samples
            if r.get("anchor_close")
        ]
        entry: Dict[str, Any] = {
            "label": label,
            "n": n,
            "mape_mean_pct": round(float(np.mean(ape)), 3),
            "mape_median_pct": round(float(np.median(ape)), 3),
            "hit_1pct": round(hit1 / n * 100.0, 2),
            "hit_25pct": round(hit25 / n * 100.0, 2),
            "direction_hit_rate_pct": round(dir_ok / dir_n * 100.0, 2) if dir_n else None,
            "anchor_mape_mean_pct": round(float(np.mean(anchor_ape)), 3) if anchor_ape else None,
        }
        if key == "high":
            contained = sum(1 for r in samples if float(r[pred_col]) >= float(r[actual_col]))
            entry["containment_pct"] = round(contained / n * 100.0, 2)
        elif key == "low":
            contained = sum(1 for r in samples if float(r[pred_col]) <= float(r[actual_col]))
            entry["containment_pct"] = round(contained / n * 100.0, 2)
        out[key] = entry

    band_rows = [
        r for r in rows
        if r.get("pred_high") and r.get("pred_low")
        and r.get("actual_high") and r.get("actual_low") and r.get("anchor_close")
    ]
    if band_rows:
        pred_width = [
            (float(r["pred_high"]) - float(r["pred_low"])) / float(r["anchor_close"]) * 100.0
            for r in band_rows
        ]
        actual_width = [
            (float(r["actual_high"]) - float(r["actual_low"])) / float(r["anchor_close"]) * 100.0
            for r in band_rows
        ]
        both = sum(
            1 for r in band_rows
            if float(r["pred_low"]) <= float(r["actual_low"])
            and float(r["pred_high"]) >= float(r["actual_high"])
        )
        pred_mean = float(np.mean(pred_width))
        actual_mean = float(np.mean(actual_width))
        out["band"] = {
            "label": "振幅区间",
            "n": len(band_rows),
            "pred_width_mean_pct": round(pred_mean, 3),
            "actual_width_mean_pct": round(actual_mean, 3),
            "width_ratio": round(pred_mean / actual_mean, 3) if actual_mean else None,
            "both_contained_pct": round(both / len(band_rows) * 100.0, 2),
        }
    return out


def stats(*, days: Optional[int] = None, code: Optional[str] = None) -> Dict[str, Any]:
    """已核对记录的精度汇总：MAPE / 命中率 / 方向 / 区间覆盖 / 四档定级分布。

    「标准」= 实盘精度验收口径（MAPE 优于随机游走）；这里额外给出可读的分级，
    便于一眼看出「今天有多少单精准、多少单错了」。

    传入 ``code`` 时只汇总该标的：界面按个股过滤台账时，表头的定级分布/命中率
    必须与表格里的同一只股票对齐，否则会出现「表里只有这只股、表头却是全市场」。
    """
    rows = [r for r in list_recent(code=code, days=days, limit=5000) if r.get("actual_close")]
    if not rows:
        return {
            "verified": 0,
            "grades": {},
            "field_thresholds_pct": {"hit_1pct": 1.0, "hit_25pct": 2.5},
            "fields": _field_stats([]),
        }
    import numpy as np

    ape = [abs(r["pred_close"] - r["actual_close"]) / r["actual_close"] * 100 for r in rows]
    hits = sum(1 for r in rows if abs(r["pred_close"] / r["actual_close"] - 1) * 100 <= 1.0)
    anchor_ape = [
        abs(r["anchor_close"] - r["actual_close"]) / r["actual_close"] * 100
        for r in rows
        if r.get("anchor_close")
    ]
    grades: Dict[str, int] = {}
    dir_ok = dir_n = 0
    covered = cov_n = 0
    for r in rows:
        g = grade_row(r)
        if g["grade"]:
            grades[g["grade"]] = grades.get(g["grade"], 0) + 1
        if g["direction_ok"] is not None:
            dir_n += 1
            dir_ok += int(g["direction_ok"])
        if r.get("range_low") is not None and r.get("range_high") is not None:
            cov_n += 1
            covered += int(r["range_low"] <= r["actual_close"] <= r["range_high"])
    result = {
        "verified": len(rows),
        "mape_mean_pct": round(float(np.mean(ape)), 3),
        "mape_median_pct": round(float(np.median(ape)), 3),
        "hit_rate_pct": round(hits / len(rows) * 100, 2),
        "anchor_mape_mean_pct": round(float(np.mean(anchor_ape)), 3) if anchor_ape else None,
        "direction_hit_rate_pct": round(dir_ok / dir_n * 100, 2) if dir_n else None,
        "range_coverage_pct": round(covered / cov_n * 100, 2) if cov_n else None,
        "grades": grades,
        "grade_thresholds_pct": {
            "精准": _GRADE_EXACT_PCT, "标准": _GRADE_NORMAL_PCT,
            "偏离": _GRADE_DEVIATED_PCT, "错误": f">{_GRADE_DEVIATED_PCT} 或方向反转",
        },
        "field_thresholds_pct": {"hit_1pct": 1.0, "hit_25pct": 2.5},
        "fields": _field_stats(rows),
    }
    markets = sorted({str(r.get("market") or "unknown") for r in rows})
    if len(markets) > 1:
        result["by_market"] = {
            market: _field_stats([
                r for r in rows if str(r.get("market") or "unknown") == market
            ])
            for market in markets
        }
    return result


# CSV 导出列（顺序固定，便于本地表格/脚本直接消费）
_CSV_COLUMNS = [
    "stock_code", "stock_name", "as_of_date", "target_date", "market",
    "display_open", "display_high", "display_low", "display_close", "display_source",
    "anchor_close", "pred_open", "pred_high", "pred_low", "pred_close",
    "raw_open", "raw_high", "raw_low", "raw_close",
    "model_raw_open", "model_raw_high", "model_raw_low", "model_raw_close",
    "model_raw_physical_invalid", "model_raw_limit_clipped",
    "model_raw_gap_pct", "model_raw_amplitude_pct", "model_raw_first_bar_dispersion_pct",
    "consensus_score", "path_calibration_factor", "regime",
    "shrink_k", "confidence",
    "range_low", "range_high", "range_risk",
    "actual_open", "actual_high", "actual_low", "actual_close",
    "dev_open_pct", "dev_high_pct", "dev_low_pct", "dev_close_pct", "dev_close_abs",
    "grade", "max_dev_field", "predicted_at", "verified_at",
]


def render_csv(*, days: Optional[int] = None, code: Optional[str] = None) -> str:
    """把留存台账渲染成 CSV 文本（utf-8-sig BOM 由调用方决定是否加）。"""
    import csv
    import io

    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=_CSV_COLUMNS, extrasaction="ignore")
    w.writeheader()
    for r in list_recent(code=code, days=days, limit=5000):
        w.writerow({**r, "grade": r.get("grade")})
    return buf.getvalue()


def export_csv(*, path: Optional[str] = None, days: Optional[int] = None,
               code: Optional[str] = None) -> Dict[str, Any]:
    """把留存台账导出为 CSV 文件（含 BOM，Excel 可直接打开）。返回 ``{"path", "rows"}``。"""
    if path is None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = str(_ledger_path().parent / f"kronos_next_day_ledger_{stamp}.csv")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    rows = list_recent(code=code, days=days, limit=5000)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        f.write(render_csv(days=days, code=code))
    return {"path": path, "rows": len(rows)}


# ─────────────────────────────────────────────────────────────────────────────
# 收盘后自动回测
# ─────────────────────────────────────────────────────────────────────────────
def _meta_get(key: str) -> Optional[str]:
    conn = _connect()
    try:
        row = conn.execute("SELECT value FROM ledger_meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None
    finally:
        conn.close()


def _meta_set(key: str, value: str) -> None:
    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO ledger_meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        conn.commit()
    finally:
        conn.close()


def is_backtest_enabled() -> bool:
    """是否启用收盘后自动回测（`KRONOS_NEXT_DAY_BACKTEST_ENABLED=0` 可关闭）。"""
    raw = str(os.getenv("KRONOS_NEXT_DAY_BACKTEST_ENABLED", "1")).strip().lower()
    return raw not in ("0", "false", "no", "off")


def is_write_disabled() -> bool:
    """诊断模式：`KRONOS_NEXT_DAY_LEDGER_DISABLE_WRITE=1` 时不写台账。

    用于复现类排查 —— 例如 monkeypatch 历史数据后重跑 ``forecast_klines``，
    这类运行会产生线上不可能出现的记录（如 ``as_of_date`` 是上一交易日），
    一旦入库就会按"真实预测"参与回测与定级统计。
    """
    raw = str(os.getenv("KRONOS_NEXT_DAY_LEDGER_DISABLE_WRITE", "")).strip().lower()
    return raw in ("1", "true", "yes", "on")


def should_run_now(now: Optional[datetime] = None) -> tuple:
    """是否需要执行收盘后回测：(bool, 原因)。交易日 + 已过窗口起点 + 当日未跑过。"""
    now = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    if now.hour * 60 + now.minute < _BACKTEST_START_MINUTE:
        return False, "before_window"
    try:
        from src.core.trading_calendar import is_market_open

        if not is_market_open("cn", now.date()):
            return False, "non_trading_day"
    except Exception:  # noqa: BLE001 - 日历不可用时不阻断（回测本身幂等）
        pass
    if _meta_get("last_backtest_date") == now.date().isoformat():
        return False, "already_done"
    return True, "in_window"


def run_daily_backtest(*, export: bool = True) -> Dict[str, Any]:
    """收盘后回测：回填实际值/偏离 → 汇总精度与定级 → （可选）导出当天 CSV 快照。

    幂等：``verify_pending`` 只填一次；重复执行不会改写已核对的历史。
    """
    filled = verify_pending()
    summary = stats()
    out: Dict[str, Any] = {"filled": filled, "stats": summary}
    if export:
        try:
            today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
            out["export"] = export_csv(
                path=str(_ledger_path().parent / "kronos_next_day_csv" / f"next_day_ledger_{today}.csv")
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[NDL] CSV 快照导出失败: %s", exc)
    _meta_set("last_backtest_date", datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat())
    logger.info(
        "[NDL] 收盘后回测完成：回填 %d 条，已核对 %d 条，定级 %s",
        filled, summary.get("verified", 0), summary.get("grades"),
    )
    return out


# ── 全盘留存（每夜把全市场跑一遍写进台账）───────────────────────────────────
#
# 为什么单独一条链路：Tier 1 Kronos 单只实测 ~37 秒，5300 只 ≈ 55 小时/轮，
# 物理上跑不完一天一轮；Tier 2（自有引擎 engine-v3）实测 ~0.73 秒/只 → 全盘约 1 小时，
# 可以每夜跑。全盘留存只为「预测 vs 实际」的历史回测服务，所以行里标注 engine_tier，
# 回测时可以按来源分别统计，不和 Kronos 的留存混在一起算偏离。
_MARKET_RETENTION_START_MINUTE = int(
    os.getenv("KRONOS_NEXT_DAY_MARKET_RETENTION_MINUTE", "1150") or 1150  # 19:10
)
_MARKET_RETENTION_INTERVAL_SECONDS = int(
    os.getenv("KRONOS_NEXT_DAY_MARKET_RETENTION_INTERVAL_SECONDS", "300") or 300
)


def is_market_retention_enabled() -> bool:
    """全盘每夜留存开关（默认关闭；跑一轮约 1 小时，由运营显式开启）。"""
    return str(os.getenv("KRONOS_NEXT_DAY_MARKET_RETENTION_ENABLED", "")).strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _market_codes(*, limit: int = 0, min_amount_yi: float = 0.0) -> List[str]:
    """取最近一个交易日全市场代码（可按成交额门槛 / 条数收窄），按成交额降序。"""
    path = _warehouse_path()
    if not path.is_file():
        return []
    try:
        import duckdb

        con = duckdb.connect(str(path), read_only=True)
        try:
            latest = con.execute("SELECT max(trade_date) FROM daily_bars").fetchone()[0]
            if latest is None:
                return []
            rows = con.execute(
                "SELECT code, sum(amount) AS amt FROM daily_bars WHERE trade_date = ? GROUP BY code",
                [latest],
            ).fetchall()
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001 - 仓库不可用时不误写
        logger.warning("[NDL] 全盘留存取代码列表失败: %s", exc)
        return []

    items = [(str(code), float(amount or 0.0)) for code, amount in rows]
    if min_amount_yi > 0:
        items = [item for item in items if item[1] >= float(min_amount_yi) * 1e8]
    items.sort(key=lambda item: item[1], reverse=True)
    codes = [code for code, _ in items]
    return codes[: int(limit)] if limit and limit > 0 else codes


def run_market_retention(
    *,
    limit: int = 0,
    min_amount_yi: float = 0.0,
    progress_every: int = 200,
) -> Dict[str, Any]:
    """跑一遍全市场（Tier 2 引擎）并写入台账；可重入，已存在的目标日自动跳过。"""
    codes = _market_codes(limit=limit, min_amount_yi=min_amount_yi)
    if not codes:
        return {"success": False, "message": "仓库不可用或没有可用代码", "total": 0}

    from src.services.kronos.deterministic import deterministic_forecast

    conn = _connect()
    try:
        done = {
            (str(code).strip().upper(), str(target)[:10])
            for code, target in conn.execute("SELECT stock_code, target_date FROM next_day_forecasts")
        }
    finally:
        conn.close()

    started = datetime.now(ZoneInfo("Asia/Shanghai"))
    written = skipped = failed = skipped_unfinished = 0
    target_date = ""
    for index, code in enumerate(codes, start=1):
        try:
            result = deterministic_forecast(code)
        except Exception as exc:  # noqa: BLE001 - 单只失败不影响全盘
            failed += 1
            logger.debug("[NDL] 全盘留存单只失败 %s: %s", code, exc)
            continue
        if not result.get("success"):
            failed += 1
            continue
        target = str(result.get("next_trading_date") or "")[:10]
        target_date = target or target_date
        market = result.get("market") or _market_of(code)
        if _anchor_is_unfinished(str(result.get("as_of_date") or ""), market):
            # 锚点是今天且尚未收盘：盘中快照不留存（与预测主链路同一守卫）
            skipped_unfinished += 1
            continue
        if not target or (str(code).strip().upper(), target) in done:
            skipped += 1
            continue
        if record_forecast(
            stock_code=code,
            stock_name=result.get("stock_name"),
            as_of_date=result.get("as_of_date"),
            target_date=target,
            summary=result.get("summary") or {},
            market=market,
            engine_tier=str(result.get("engine_tier") or result.get("model_type") or "engine"),
        ):
            written += 1
            done.add((str(code).strip().upper(), target))
        else:
            skipped += 1
        if progress_every > 0 and index % progress_every == 0:
            logger.info(
                "[NDL] 全盘留存进度 %d/%d：写入 %d、跳过 %d、失败 %d",
                index, len(codes), written, skipped, failed,
            )

    elapsed = (datetime.now(ZoneInfo("Asia/Shanghai")) - started).total_seconds()
    out = {
        "success": True,
        "total": len(codes),
        "written": written,
        "skipped": skipped,
        "skipped_unfinished_anchor": skipped_unfinished,
        "failed": failed,
        "target_date": target_date,
        "engine_tier": "engine",
        "elapsed_seconds": round(elapsed, 1),
    }
    logger.info(
        "[NDL] 全盘留存完成：%d 只，写入 %d、跳过 %d（其中锚点未收盘 %d）、失败 %d，目标日 %s，耗时 %.0f 秒",
        len(codes), written, skipped, skipped_unfinished, failed, target_date or "-", elapsed,
    )
    return out


def _market_of(code: str) -> str:
    try:
        from src.core.trading_calendar import get_market_for_stock

        return get_market_for_stock(code) or "cn"
    except Exception:  # noqa: BLE001
        return "cn"


def _anchor_is_unfinished(anchor_day: str, market: str = "cn") -> bool:
    """锚点是「今天」且今天还没收盘 → 盘中快照，不留存。

    与预测主链路共用同一口径（``_anchor_is_unfinished_today``）：手动在盘中跑全盘时，
    数据源往往会带出「今天」这根未收盘的 bar，若照写，偏离会被锚点误差污染，
    还会按「同标的同目标日保留首条」把收盘后的正式行挤掉。
    """
    if not anchor_day:
        return False
    try:
        anchor = date.fromisoformat(str(anchor_day)[:10])
    except Exception:  # noqa: BLE001
        return False
    try:
        from src.core.trading_calendar import get_market_now, infer_market_phase
        from src.services.kronos.service import _anchor_is_unfinished_today

        now = get_market_now(market or "cn")
        phase = infer_market_phase(market or "cn", now)
    except Exception:  # noqa: BLE001 - 没有日历就按当地时间兜底
        from src.services.kronos.service import _anchor_is_unfinished_today

        now, phase = datetime.now(), None
    return _anchor_is_unfinished_today(anchor, now, market or "cn", phase)


def should_run_market_retention_now() -> tuple[bool, str]:
    """是否该跑全盘留存：交易日、过了 19:10、且今天还没跑过。"""
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    if now.hour * 60 + now.minute < _MARKET_RETENTION_START_MINUTE:
        return False, "before_window"
    try:
        from src.core.trading_calendar import is_market_open

        if not is_market_open("cn", now.date()):
            return False, "non_trading_day"
    except Exception:  # noqa: BLE001 - 日历不可用时不阻断（留存本身幂等）
        pass
    if _meta_get("last_market_retention_date") == now.date().isoformat():
        return False, "already_done"
    return True, "ok"


def start_market_retention_scheduler() -> "threading.Thread":
    """启动后台守护线程：交易日 19:10 起跑一次全盘留存。"""
    import time as _time

    def _loop() -> None:
        logger.info(
            "[NDL] 全盘留存调度线程已启动（交易日 %02d:%02d 起）",
            _MARKET_RETENTION_START_MINUTE // 60,
            _MARKET_RETENTION_START_MINUTE % 60,
        )
        while True:
            try:
                ok, reason = should_run_market_retention_now()
                if ok:
                    run_market_retention()
                    _meta_set(
                        "last_market_retention_date",
                        datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat(),
                    )
                elif reason not in ("before_window", "already_done"):
                    logger.debug("[NDL] 全盘留存本轮跳过，原因=%s", reason)
            except Exception:  # noqa: BLE001 - 调度循环永不退出
                logger.exception("[NDL] 全盘留存调度异常")
            _time.sleep(_MARKET_RETENTION_INTERVAL_SECONDS)

    thread = threading.Thread(target=_loop, daemon=True, name="next-day-market-retention")
    thread.start()
    return thread


def start_backtest_scheduler(interval_seconds: Optional[int] = None) -> "threading.Thread":
    """启动后台守护线程：收盘后窗口内每 5 分钟检查一次，每个交易日跑一次回测。"""
    import time as _time

    interval = int(interval_seconds or _BACKTEST_INTERVAL_SECONDS)

    def _loop() -> None:
        logger.info("[NDL] 收盘后回测调度线程已启动（窗口起点 %02d:%02d，交易日）",
                    _BACKTEST_START_MINUTE // 60, _BACKTEST_START_MINUTE % 60)
        while True:
            try:
                ok, reason = should_run_now()
                if ok:
                    run_daily_backtest()
                elif reason not in ("before_window", "already_done"):
                    logger.debug("[NDL] 本轮跳过，原因=%s", reason)
            except Exception:  # noqa: BLE001 - 调度循环永不退出
                logger.exception("[NDL] 回测调度异常")
            _time.sleep(interval)

    thread = threading.Thread(target=_loop, daemon=True, name="next-day-backtest-scheduler")
    thread.start()
    return thread


def _main() -> int:
    ap = argparse.ArgumentParser(description="下一交易日预测历史留存台账")
    ap.add_argument("cmd", choices=["verify", "prune", "list", "stats", "export", "backtest", "market"])
    ap.add_argument("--code", default="")
    ap.add_argument("--days", type=int, default=None)
    ap.add_argument("--limit", type=int, default=0, help="0=不限（list 缺省按 200 条）")
    ap.add_argument("--out", default="", help="export 的输出路径（缺省自动命名）")
    ap.add_argument("--min-amount-yi", type=float, default=0.0,
                    help="market：只留存当日成交额不低于该值（亿元）的标的，0=全盘")
    args = ap.parse_args()

    if args.cmd == "verify":
        print(f"回填 {verify_pending(limit=args.limit)} 条")
    elif args.cmd == "prune":
        print(f"清理 {prune(keep_days=args.days)} 条")
    elif args.cmd == "export":
        info = export_csv(path=args.out or None, days=args.days, code=args.code or None)
        print(f"已导出 {info['rows']} 行 -> {info['path']}")
    elif args.cmd == "backtest":
        print(json.dumps(run_daily_backtest(export=False), ensure_ascii=False, indent=2))
    elif args.cmd == "market":
        # 全盘留存（Tier 2 引擎）：默认全市场，--limit 截断、--min-amount-yi 过滤。
        print(json.dumps(
            run_market_retention(limit=args.limit, min_amount_yi=args.min_amount_yi),
            ensure_ascii=False,
            indent=2,
        ))
    elif args.cmd == "list":
        for r in list_recent(code=args.code or None, days=args.days, limit=args.limit or 200):
            print(json.dumps(r, ensure_ascii=False))
    else:
        print(json.dumps(stats(days=args.days), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
