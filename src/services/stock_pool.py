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
from typing import Any, Dict, List, Optional, Tuple

from src.db.sqlite_connect import connect_sqlite

try:  # 行情时间戳一律按中国市场口径解释（与 data_provider 的 _CN_TZ 同义）
    from zoneinfo import ZoneInfo

    _CN_TZ = ZoneInfo("Asia/Shanghai")
except Exception:  # noqa: BLE001 - 缺 tzdata 时退化为固定 +8
    from datetime import timedelta

    _CN_TZ = timezone(timedelta(hours=8))

DEFAULT_DB_PATH = "./data/stock_analysis.db"
DEFAULT_FRESH_TTL_SECONDS = 60

#: 池内行情被当作「可直接秒回」的时效（秒）。
#: **盘中**默认 180s（2026-10-16 用户确认可接受「最多 2~5 分钟前的价」）。
#: 缘由是实测数据：把窗口从 60s 放宽到 180s/1800s，命中率只从 50% 变到 50%/51%——
#: 卡住命中率的不是时效，而是写入频率（池内近半行是几十分钟前写的）。既然放宽窗口
#: 几乎不损失命中率，那就用它换上游请求量：盘中同一只票 3 分钟内只回源一次。
#: **收盘后**当日收盘价不会再变，仍走上游取数纯属浪费，故更宽（默认 12h，跨到下一交易日开盘前）。
#: 两个值都可调，便于按行情源压力与「价格新鲜度」偏好取舍。
DEFAULT_QUOTE_FRESH_SECONDS = float(os.getenv("POOL_QUOTE_FRESH_SECONDS", "180") or 180)
DEFAULT_QUOTE_FRESH_SECONDS_CLOSED = float(
    os.getenv("POOL_QUOTE_FRESH_SECONDS_CLOSED", "43200") or 43200)

#: 池优先读的命中/未命中计数（进程内，供排障与「到底有没有读池」的核验）
_quote_stats: Dict[str, int] = {
    "hit_fresh": 0, "hit_closed": 0, "miss_empty": 0, "miss_no_price": 0, "miss_stale": 0,
}
_quote_stats_lock = threading.Lock()

# 建表只在每个库文件上执行一次（此前每请求都跑一次 DDL，会把 2 核机器打满 —— 2026-10-14 线上 504）
_schema_ready_paths: set = set()
_schema_lock = threading.Lock()


def _db_path(db_path: Optional[str] = None) -> str:
    return db_path or os.getenv("DATABASE_PATH", DEFAULT_DB_PATH)


def _connect(db_path: Optional[str] = None) -> sqlite3.Connection:
    busy_timeout_ms = int(os.getenv("SQLITE_BUSY_TIMEOUT_MS", "3000") or 3000)
    return connect_sqlite(
        _db_path(db_path),
        timeout=5,
        pragmas=("PRAGMA journal_mode=WAL", f"PRAGMA busy_timeout={busy_timeout_ms}"),
        ignore_pragma_errors=True,
    )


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
    return _pool_row_to_dict(row)


def _pool_row_to_dict(row: Any) -> Dict[str, Any]:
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


def get_stocks_readonly(
    codes: Any,
    *,
    db_path: Optional[str] = None,
) -> Dict[str, Dict[str, Any]]:
    """批量版 :func:`get_stock_readonly`：一次连接 + 一条 IN 查询。

    缺分兜底会传几百上千只代码，逐个开连接时每次 ``PRAGMA journal_mode=WAL`` 都可能等写锁，
    在 async 端点里同步执行会把整个事件循环卡死（2026-11-13 线上 8000 端口无响应）。
    """
    cleaned: list = []
    for code in codes or ():
        clean = str(code or "").strip().upper()
        if clean:
            cleaned.append(clean)
    if not cleaned:
        return {}
    try:
        conn = _connect(db_path)
    except sqlite3.Error:
        return {}
    try:
        placeholders = ",".join("?" for _ in cleaned)
        rows = conn.execute(
            "SELECT code, name, payload_json, data_ts, updated_at, analysis_status, source "
            f"FROM stock_pool WHERE code IN ({placeholders})",
            tuple(cleaned),
        ).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    return {row[0]: _pool_row_to_dict(row) for row in rows}


def _to_float(value: Any) -> Optional[float]:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out else None      # NaN


def _age_seconds(stamp: Any, ref: datetime) -> Optional[float]:
    """时间戳距现在的秒数；无法解析返回 None（裸时间按行情口径 Asia/Shanghai 解释）。"""
    if not stamp:
        return None
    try:
        parsed = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_CN_TZ)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=_CN_TZ)
    return max(0.0, (ref - parsed.astimezone(_CN_TZ)).total_seconds())


def _bump_quote_stat(key: str) -> None:
    with _quote_stats_lock:
        _quote_stats[key] = int(_quote_stats.get(key, 0)) + 1


def pooled_quote_stats() -> Dict[str, int]:
    """池优先读的命中/未命中计数（进程内）：`hit_fresh` 盘中命中、`hit_closed` 收盘后命中、
    `miss_*` 分别是无行/无价/过期。排障时一眼看出「查看个股到底有没有读公共池」。"""
    with _quote_stats_lock:
        return dict(_quote_stats)


def reset_pooled_quote_stats() -> None:
    with _quote_stats_lock:
        for key in _quote_stats:
            _quote_stats[key] = 0


def pooled_quote_usable(
    payload: Optional[Dict[str, Any]],
    stamp: Any,
    *,
    now: Optional[datetime] = None,
    record: bool = True,
) -> Tuple[bool, Optional[float]]:
    """池内行情能否**直接秒回**：(是否可用, 数据年龄秒)。

    口径收在一处（此前 K 线侧与单只行情侧各写一份 `<= 60s` 的判断，窗口与字段名都容易走偏）：
      · 无行情价 → 不可用（``miss_no_price``）；
      · 行情时间戳不可解析 → 不可用（``miss_empty``）；
      · 盘中：年龄 ≤ ``POOL_QUOTE_FRESH_SECONDS``（默认 180s）→ 可用；
      · **收盘后**（payload 自带 ``market_phase`` 为 postmarket/non_trading/lunch_break… 即非盘中）：
        当日数据不会再变，年龄 ≤ ``POOL_QUOTE_FRESH_SECONDS_CLOSED``（默认 12h）→ 可用。
        这是本次「加强优化」：收盘后查看个股不必再白跑一次上游取数。
      · payload 没带 ``market_phase`` 时按**盘中**这一档从严处理（宁可多取一次上游）。
    """
    if pooled_price(payload) is None:
        if record:
            _bump_quote_stat("miss_no_price")
        return False, None
    ref = now or datetime.now(_CN_TZ)
    age = _age_seconds(stamp, ref)
    if age is None:
        if record:
            _bump_quote_stat("miss_empty")
        return False, None
    phase = str((payload or {}).get("market_phase") or "").strip().lower()
    closed = phase in ("postmarket", "non_trading", "lunch_break")
    if closed:
        # 收盘后 12h 放宽的前提是「同一交易日的收盘快照」；隔夜残留行即使仍标着
        # postmarket，也不能在次日被当成当日已收盘数据秒回（2026-12-30 事故 C-01）。
        try:
            parsed_dt = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
            if parsed_dt.tzinfo is None:
                parsed_dt = parsed_dt.replace(tzinfo=_CN_TZ)
            ref_dt = ref if ref.tzinfo else ref.replace(tzinfo=_CN_TZ)
            if parsed_dt.astimezone(_CN_TZ).date() != ref_dt.astimezone(_CN_TZ).date():
                closed = False
        except (TypeError, ValueError):
            closed = False
    ttl = DEFAULT_QUOTE_FRESH_SECONDS_CLOSED if closed else DEFAULT_QUOTE_FRESH_SECONDS
    if age <= ttl:
        if record:
            _bump_quote_stat("hit_closed" if closed else "hit_fresh")
        return True, age
    if record:
        _bump_quote_stat("miss_stale")
    return False, age


def pooled_price(payload: Optional[Dict[str, Any]]) -> Optional[float]:
    """池内行情价：写入方有**两族**字段名，读取方必须都认。

    2026-10-16 全链路盘查发现（「读了公共池却命中不到」的根因之一）：
    - `kline_service._build_quote`（K线/批量实时行情）只认 ``price``；
    - `stocks/{code}/quote` 只认 ``current_price``；
    而池子里两族行都有——``kline_service`` 与行情热池写 ``price``（source=realtime_quote），
    `pool_analyze_batch` 与单只行情回填写 ``current_price``（source=pool_batch/quote）。
    于是两边的「池优先秒回」各自漏掉一半行、白白回落去抓上游（点击个股变慢的老问题）。
    这里统一成「都认」，谁写谁的、读的一方不再挑形状。
    """
    for key in ("price", "current_price"):
        value = _to_float((payload or {}).get(key))
        if value:
            return value
    return None


def pooled_change_pct(payload: Optional[Dict[str, Any]]) -> Optional[float]:
    """池内涨跌幅（%）：``change_pct`` / ``change_percent`` 两族都认（同上，别再挑形状）。"""
    for key in ("change_pct", "change_percent"):
        value = _to_float((payload or {}).get(key))
        if value is not None:
            return value
    return None


def merge_payload(
    code: str,
    updates: Dict[str, Any],
    *,
    db_path: Optional[str] = None,
) -> bool:
    """把若干字段**合并**进池内该票的 payload（读-改-写，不覆盖其它字段）。

    为什么需要「合并」而不是直接 upsert：池里多个写入方共用同一列 ``payload_json``
    （行情族写 ``price``/``current_price``，分析族写报告字段，预测族写四价……）。
    谁要是整列覆盖，就会把别人的字段冲掉（例如预测同步会顺手抹掉行情字段，
    让「池优先秒回」失效）。``data_ts``/``source`` 这里刻意不传——``upsert_stock``
    对它们用 COALESCE，留空即保留原值，行情新鲜度戳不会被预测时间顶替。
    """
    clean = str(code or "").strip().upper()
    if not clean or not updates:
        return False
    row = get_stock(clean, db_path=db_path)
    if row is None:
        return False
    payload = dict(row.get("payload") or {})
    payload.update(updates)
    upsert_stock(clean, name=row.get("name"), payload=payload, db_path=db_path)
    return True


def aggregate_market_snapshot(
    *,
    max_age_seconds: float = 900.0,
    min_coverage: int = 500,
    now: Optional[datetime] = None,
    db_path: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """把共享池里的实时快照聚合成「涨跌家数 / 涨跌停家数」（只读、一次查询、不抓数）。

    为什么需要它：分钟级盯盘每轮都要市场情绪，而 ``get_market_stats()`` 在没配
    TickFlow 时会回落成**全市场实时快照抓取**（akshare 分页，实测 1~2 分钟、59 页），
    是这条链上最重的一段。池子本来就由 ``dsa-pool-day`` 按 10 分钟刷新一批，
    直接聚合它即可（毫秒级）。

    口径与失败语义：
    - 只统计「池内 + payload 带涨跌幅 + 交易日=今天 + 时间戳在 ``max_age_seconds`` 内」的行；
    - 涨跌停用 ``price_limit`` 的板块口径（含 ST/北交所/新股窗口），算不出就不计；
    - 新鲜行不足 ``min_coverage`` 时返回 ``None``：**宁可回落实时源，也不拿半池子当全市场**。
    """
    try:
        conn = _connect(db_path)
    except sqlite3.Error:
        return None
    try:
        rows = conn.execute(
            "SELECT code, name, payload_json, data_ts FROM stock_pool"
        ).fetchall()
    except sqlite3.Error:
        return None
    finally:
        conn.close()

    ref = now or datetime.now(_CN_TZ)
    today = ref.strftime("%Y-%m-%d")
    up = down = flat = 0
    limit_up = limit_down = 0
    fresh = 0
    for code, name, payload_json, data_ts in rows:
        if not payload_json:
            continue
        try:
            payload = json.loads(payload_json)
        except (TypeError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        trade_date = str(payload.get("trade_date") or payload.get("date") or "")[:10]
        if trade_date and trade_date != today:
            continue
        age = _age_seconds(data_ts, ref)
        if age is not None and age > max_age_seconds:
            continue
        change = _to_float(payload.get("change_pct"))
        if change is None:
            change = _to_float(payload.get("change_percent"))
        if change is None:
            continue
        fresh += 1
        if change > 0:
            up += 1
        elif change < 0:
            down += 1
        else:
            flat += 1
        prev_close = _to_float(payload.get("prev_close"))
        price = _to_float(payload.get("price"))
        if price is None:
            price = _to_float(payload.get("current_price"))
        if prev_close and price:
            try:
                from src.core.price_limit import limit_prices

                hi, lo = limit_prices(code, prev_close, as_of=ref.date(), name=name)
            except Exception:  # noqa: BLE001 - 涨跌停口径缺失不影响宽度统计
                hi = lo = None
            if hi is not None and price >= hi - 1e-6:
                limit_up += 1
            elif lo is not None and price <= lo + 1e-6:
                limit_down += 1

    if fresh < max(1, int(min_coverage)):
        return None
    return {
        "up_count": up,
        "down_count": down,
        "flat_count": flat,
        "limit_up_count": limit_up,
        "limit_down_count": limit_down,
        "total_count": up + down + flat,
        "stats_source": "pool",
        "pool_rows": len(rows),
        "pool_fresh": fresh,
        "as_of": ref.isoformat(),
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


def _read_latest_forecast(code: str) -> Optional[Dict[str, Any]]:
    """只读：该票最近一条「次日四价预测」（来自**台账库**，不是池库）。

    2026-10-16 线上核对发现的真问题：台账早已拆到独立库（``data/kronos_next_day_ledger.db``），
    而池库（``data/stock_analysis.db``，67 张表）里根本没有 ``next_day_forecasts``——
    旧实现在池库里查，语句直接报错又被静默吞掉，于是「池内行情 + 最近一次次日四价」这条设计
    长期只剩行情那半截（``forecast`` 恒为 None）；旧 SQL 还 select 了台账里**已不存在**的
    ``grade`` 列，即使同库也查不出来。现在改为按台账库读，并且**只取实际存在的列**：
    缺列以 None 补位，返回形状保持不变（消费方无需改），任何异常都 fail-open 返回 None。
    """
    clean = str(code or "").strip().upper()
    if not clean:
        return None
    try:
        from src.services.kronos.next_day_ledger import ledger_db_path

        ledger_path = str(ledger_db_path())
    except Exception:  # noqa: BLE001 - 拿不到台账口径就当没有预测
        return None
    try:
        conn = _connect(ledger_path)
    except sqlite3.Error:
        return None
    columns = (
        "target_date", "anchor_close",
        "pred_open", "pred_high", "pred_low", "pred_close",
        "actual_open", "actual_high", "actual_low", "actual_close",
        "dev_close_pct", "grade",
    )
    try:
        existing = {row[1] for row in conn.execute("PRAGMA table_info(next_day_forecasts)")}
        if not existing:
            return None
        names = [name for name in columns if name in existing]
        row = conn.execute(
            "SELECT %s FROM next_day_forecasts WHERE stock_code = ? "
            "ORDER BY target_date DESC LIMIT 1" % ", ".join(names),
            (clean,),
        ).fetchone()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    if row is None:
        return None
    forecast = dict.fromkeys(columns)      # 形状稳定：缺列给 None
    forecast.update(dict(zip(names, row, strict=False)))
    return forecast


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
    # 读台账库（独立成库，见 _read_latest_forecast 的说明）；db_path 保留仅为兼容旧调用
    forecast = _read_latest_forecast(clean)
    if not forecast:
        return None
    try:
        open_px = float(forecast.get("pred_open"))
        close_px = float(forecast.get("pred_close"))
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
    snapshot["forecast"] = _read_latest_forecast(clean)
    return snapshot
