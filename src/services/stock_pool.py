# -*- coding: utf-8 -*-
"""全市场个股数据公共池 + 个人账户延迟绑定。

设计要点（对应需求 1/2/3/5）：
- ``stock_pool`` 是全局共用池：按 code 存基础信息、指标快照(payload_json)、
  行情时间戳(data_ts)与更新时间，不与任何用户绑定；
- ``user_stock_bindings`` 是个人列表：只在用户主动搜索某只个股时写入一行
  (幂等 upsert)，避免把全市场都塞进个人账户；
- 搜索只读公共池，不遍历用户数据；过期由调用方按 is_stale 决定是否后台刷新。

本模块只负责存储与读写语义，不做业务计算，便于在后台任务与请求主流程中复用。
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

DEFAULT_DB_PATH = "./data/stock_analysis.db"
DEFAULT_FRESH_TTL_SECONDS = 60

# 建表只在每个库文件上执行一次（此前每请求都跑一次 DDL，会把 2 核机器打满 —— 2026-10-14 线上 504）
_schema_ready_paths: set = set()
_schema_lock = threading.Lock()


def _db_path(db_path: Optional[str] = None) -> str:
    return db_path or os.getenv("DATABASE_PATH", DEFAULT_DB_PATH)


def _connect(db_path: Optional[str] = None) -> sqlite3.Connection:
    conn = sqlite3.connect(_db_path(db_path), timeout=5)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            "PRAGMA busy_timeout=%d" % int(os.getenv("SQLITE_BUSY_TIMEOUT_MS", "3000") or 3000)
        )
    except sqlite3.Error:
        pass
    return conn


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_schema(db_path: Optional[str] = None) -> None:
    """幂等建表：公共池 + 个人绑定。"""
    path = os.path.abspath(_db_path(db_path))
    if path in _schema_ready_paths:
        return
    with _schema_lock:
        if path in _schema_ready_paths:
            return
        conn = _connect(db_path)
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS stock_pool (
                    code            TEXT PRIMARY KEY,
                    name            TEXT,
                    payload_json    TEXT,
                    data_ts         TEXT,
                    updated_at      TEXT,
                    analysis_status TEXT DEFAULT 'idle',
                    source          TEXT
                );
                CREATE INDEX IF NOT EXISTS ix_stock_pool_updated ON stock_pool(updated_at);
                CREATE TABLE IF NOT EXISTS user_stock_bindings (
                    user_id  INTEGER NOT NULL,
                    code     TEXT NOT NULL,
                    bound_at TEXT,
                    source   TEXT,
                    PRIMARY KEY (user_id, code)
                );
                CREATE INDEX IF NOT EXISTS ix_user_bindings_code ON user_stock_bindings(code);
                """
            )
            conn.commit()
            _schema_ready_paths.add(path)
            # 分析基准交易日（按日期判定是否需要重算）：SQLite 不支持 ADD COLUMN IF NOT
            # EXISTS，这里单独 try，列已存在时报错忽略。
            try:
                conn.execute("ALTER TABLE stock_pool ADD COLUMN analysis_base_date TEXT")
                conn.commit()
            except sqlite3.Error:
                pass
        finally:
            conn.close()


def upsert_stock(
    code: str,
    *,
    name: Optional[str] = None,
    payload: Optional[Dict[str, Any]] = None,
    data_ts: Optional[str] = None,
    analysis_status: Optional[str] = None,
    source: Optional[str] = None,
    db_path: Optional[str] = None,
) -> None:
    """写入/更新公共池中的一只个股（全用户共享，不涉及 user_id）。"""
    clean = str(code or "").strip().upper()
    if not clean:
        return
    ensure_schema(db_path)
    conn = _connect(db_path)
    try:
        conn.execute(
            """
            INSERT INTO stock_pool (code, name, payload_json, data_ts, updated_at, analysis_status, source)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(code) DO UPDATE SET
                name            = COALESCE(excluded.name, stock_pool.name),
                payload_json    = COALESCE(excluded.payload_json, stock_pool.payload_json),
                data_ts         = COALESCE(excluded.data_ts, stock_pool.data_ts),
                updated_at      = excluded.updated_at,
                analysis_status = COALESCE(excluded.analysis_status, stock_pool.analysis_status),
                source          = COALESCE(excluded.source, stock_pool.source)
            """,
            (
                clean,
                name,
                json.dumps(payload, ensure_ascii=False) if payload is not None else None,
                data_ts,
                _now_iso(),
                analysis_status,
                source,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def analysis_payload_from_result(result: Any) -> Dict[str, Any]:
    """把一次个股分析结果压成公共池 payload（失败结果返回空 dict）。

    池内 payload 与行情回填共用同一套键（``current_price`` / ``change_percent``），
    这样「行情档」与「LLM 档」写进去的数据可以被同一批读取方消费。
    分析失败（``success=False``）时只带占位结论，写进池里会污染前端，因此不落库。
    """
    if result is None or not getattr(result, "success", False):
        return {}
    payload = {
        "current_price": getattr(result, "current_price", None),
        "change_percent": getattr(result, "change_pct", None),
        "trend_prediction": getattr(result, "trend_prediction", None),
        "operation_advice": getattr(result, "operation_advice", None),
    }
    return {key: value for key, value in payload.items() if value is not None}


def get_stock(code: str, *, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    clean = str(code or "").strip().upper()
    if not clean:
        return None
    ensure_schema(db_path)
    conn = _connect(db_path)
    try:
        row = conn.execute(
            "SELECT code, name, payload_json, data_ts, updated_at, analysis_status, source "
            "FROM stock_pool WHERE code = ?",
            (clean,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    payload = None
    if row[2]:
        try:
            payload = json.loads(row[2])
        except (TypeError, ValueError):
            payload = None
    return {
        "code": row[0],
        "name": row[1],
        "payload": payload,
        "data_ts": row[3],
        "updated_at": row[4],
        "analysis_status": row[5],
        "source": row[6],
    }


def get_stock_readonly(code: str, *, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """请求热路径专用：**只读 + 不建表 + 不抛错**。

    与 get_stock 的区别：不调用 ensure_schema（不在请求里做 DDL），表不存在或库忙时
    直接返回 None，由调用方走原有取数逻辑。这是 2026-10-14 线上 504 的直接教训。
    """
    clean = str(code or "").strip().upper()
    if not clean:
        return None
    try:
        conn = _connect(db_path)
    except sqlite3.Error:
        return None
    try:
        row = conn.execute(
            "SELECT code, name, payload_json, data_ts, updated_at, analysis_status, source "
            "FROM stock_pool WHERE code = ?",
            (clean,),
        ).fetchone()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    if row is None:
        return None
    payload = None
    if row[2]:
        try:
            payload = json.loads(row[2])
        except (TypeError, ValueError):
            payload = None
    return {
        "code": row[0],
        "name": row[1],
        "payload": payload,
        "data_ts": row[3],
        "updated_at": row[4],
        "analysis_status": row[5],
        "source": row[6],
    }


def is_stale(
    code: str,
    *,
    ttl_seconds: int = DEFAULT_FRESH_TTL_SECONDS,
    now: Optional[datetime] = None,
    db_path: Optional[str] = None,
) -> bool:
    """公共池里该股数据是否超出新鲜度阈值（无数据同样视为过期）。"""
    stock = get_stock(code, db_path=db_path)
    if not stock:
        return True
    stamp = stock.get("data_ts") or stock.get("updated_at")
    if not stamp:
        return True
    try:
        parsed = datetime.fromisoformat(str(stamp))
    except (TypeError, ValueError):
        return True
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    reference = now or datetime.now(timezone.utc)
    return (reference - parsed).total_seconds() > max(0, int(ttl_seconds))


def bind_user_stock(
    user_id: int,
    code: str,
    *,
    source: str = "search",
    db_path: Optional[str] = None,
) -> None:
    """延迟绑定：用户主动搜索某只个股时，才把它加进个人列表（幂等）。"""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return
    clean = str(code or "").strip().upper()
    if not clean:
        return
    ensure_schema(db_path)
    conn = _connect(db_path)
    try:
        conn.execute(
            """
            INSERT INTO user_stock_bindings (user_id, code, bound_at, source)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id, code) DO UPDATE SET source = excluded.source
            """,
            (uid, clean, _now_iso(), source),
        )
        conn.commit()
    finally:
        conn.close()


def list_user_bindings(user_id: int, *, db_path: Optional[str] = None) -> List[str]:
    """个人列表（只读绑定表，不影响公共池）。"""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return []
    ensure_schema(db_path)
    conn = _connect(db_path)
    try:
        rows = conn.execute(
            "SELECT code FROM user_stock_bindings WHERE user_id = ? ORDER BY bound_at DESC",
            (uid,),
        ).fetchall()
    finally:
        conn.close()
    return [r[0] for r in rows]


def pool_size(*, db_path: Optional[str] = None) -> int:
    ensure_schema(db_path)
    conn = _connect(db_path)
    try:
        return int(conn.execute("SELECT COUNT(*) FROM stock_pool").fetchone()[0])
    finally:
        conn.close()


def upsert_month_forecast(
    code: str,
    *,
    base_date: str,
    payload: Dict[str, Any],
    source: str = "month_batch",
    db_path: Optional[str] = None,
) -> None:
    """写入「未来一个月预测」到公共池（全用户共享，按 (code, base_date) 幂等）。

    一个月预测过去是每个用户各算各的；放进公共池后，任何用户读到的都是同一份。
    """
    clean = str(code or "").strip().upper()
    day = str(base_date or "").strip()
    if not clean or not day:
        return
    ensure_schema(db_path)
    conn = _connect(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS stock_month_forecast (
                code         TEXT NOT NULL,
                base_date    TEXT NOT NULL,
                payload_json TEXT,
                updated_at   TEXT,
                source       TEXT,
                PRIMARY KEY (code, base_date)
            )
            """
        )
        conn.execute(
            """
            INSERT INTO stock_month_forecast (code, base_date, payload_json, updated_at, source)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(code, base_date) DO UPDATE SET
                payload_json = excluded.payload_json,
                updated_at   = excluded.updated_at,
                source       = excluded.source
            """,
            (clean, day, json.dumps(payload, ensure_ascii=False), _now_iso(), source),
        )
        conn.commit()
    finally:
        conn.close()


def get_month_forecast_readonly(
    code: str, *, base_date: Optional[str] = None, db_path: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """请求热路径专用：只读一个月预测（不建表、不抛错，缺表/缺数据返回 None）。"""
    clean = str(code or "").strip().upper()
    if not clean:
        return None
    try:
        conn = _connect(db_path)
    except sqlite3.Error:
        return None
    try:
        if base_date:
            row = conn.execute(
                "SELECT code, base_date, payload_json, updated_at, source "
                "FROM stock_month_forecast WHERE code = ? AND base_date = ?",
                (clean, str(base_date)),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT code, base_date, payload_json, updated_at, source "
                "FROM stock_month_forecast WHERE code = ? ORDER BY base_date DESC LIMIT 1",
                (clean,),
            ).fetchone()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    if row is None:
        return None
    payload = None
    if row[2]:
        try:
            payload = json.loads(row[2])
        except (TypeError, ValueError):
            payload = None
    return {
        "code": row[0],
        "base_date": row[1],
        "payload": payload,
        "updated_at": row[3],
        "source": row[4],
    }


def is_predicted_up_day(code: str, *, db_path: Optional[str] = None) -> Optional[bool]:
    """只读：该票最近一条次日预测是否「预测收阳」（pred_close > pred_open）。

    True  = 预测收盘 > 预测开盘（可入选）
    False = 预测收盘 <= 预测开盘，或开/收字段缺失（不可入选）
    None  = 台账里没有该票的预测记录（调用方按"开启即强行过滤"自行决定排除）

    不建表、不抛错：任何异常一律按 None 处理，绝不阻塞请求主流程。
    """
    clean = str(code or "").strip().upper()
    if not clean:
        return None
    try:
        conn = _connect(db_path)
    except sqlite3.Error:
        return None
    try:
        row = conn.execute(
            "SELECT pred_open, pred_close FROM next_day_forecasts "
            "WHERE stock_code = ? ORDER BY target_date DESC LIMIT 1",
            (clean,),
        ).fetchone()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    if row is None:
        return None
    try:
        open_px = float(row[0])
        close_px = float(row[1])
    except (TypeError, ValueError):
        return False
    return close_px > open_px


def get_stock_snapshot_readonly(code: str, *, db_path: Optional[str] = None) -> Dict[str, Any]:
    """请求热路径专用：**一次只读**同时取回「池内行情」与「最近一次次日预测四价」。

    对齐口径：两者都以 code 为主键、各自带自己的时间戳/目标日，调用方直接一起渲染，
    避免"行情与预测来自两次不同请求、时间与口径打架"。缺哪一份就返回 None，
    不建表、不抛错、不阻塞。
    """
    clean = str(code or "").strip().upper()
    snapshot: Dict[str, Any] = {"code": clean, "quote": None, "forecast": None}
    if not clean:
        return snapshot
    snapshot["quote"] = get_stock_readonly(clean, db_path=db_path)
    try:
        conn = _connect(db_path)
    except sqlite3.Error:
        return snapshot
    try:
        row = conn.execute(
            "SELECT target_date, anchor_close, pred_open, pred_high, pred_low, pred_close, "
            "actual_open, actual_high, actual_low, actual_close, dev_close_pct, grade "
            "FROM next_day_forecasts WHERE stock_code = ? ORDER BY target_date DESC LIMIT 1",
            (clean,),
        ).fetchone()
    except sqlite3.Error:
        return snapshot
    finally:
        conn.close()
    if row is not None:
        snapshot["forecast"] = {
            "target_date": row[0],
            "anchor_close": row[1],
            "pred_open": row[2],
            "pred_high": row[3],
            "pred_low": row[4],
            "pred_close": row[5],
            "actual_open": row[6],
            "actual_high": row[7],
            "actual_low": row[8],
            "actual_close": row[9],
            "dev_close_pct": row[10],
            "grade": row[11],
        }
    return snapshot
