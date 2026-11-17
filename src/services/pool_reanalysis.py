# -*- coding: utf-8 -*-
"""公共池全量分段重分析：排队、断点续跑与每日增量。

背景（2026-11-11）：公共池已有 99.9% 覆盖，但池内报告的新旧差异很大。
需要一个「从最旧报告开始、按顺序、分段执行」的全量重分析任务，并且每天
把新进入全市场的标的增量补进队列，同时保证：

  * **不遗漏**：进度落在独立 SQLite，进程重启/机器重启后从断点继续；
  * **不重复**：同一周期内每只票只有一行队列记录（主键去重），已完成的
    不会被再次选中；重分析前还会检查池内报告是否已在本周期开始后更新，
    已更新则直接记为完成，避免崩溃后重复烧模型；
  * **可观察**：进度、失败重试、周期完成状态都可查询；
  * **不并发**：文件锁保证同一时刻只有一个全量/增量进程在跑。

状态库默认 ``data/pool_reanalysis_state.db``，可用
``POOL_REANALYSIS_STATE_PATH`` 覆盖，与业务库解耦，清理状态不影响报告。
"""

from __future__ import annotations

import logging
import os
import sqlite3
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from src.storage import DatabaseManager, PoolAnalysis, pool_code_key

logger = logging.getLogger(__name__)

DEFAULT_STATE_PATH = "./data/pool_reanalysis_state.db"
DEFAULT_MAX_ATTEMPTS = 3
# 合法调用方（dsa-pool-*.service）最长持有时间受 TimeoutStartSec 约束（上限 1800s），
# 45 分钟留足余量；崩溃遗留的锁最多只阻塞一次触发，而不是原 4 小时。
DEFAULT_LOCK_STALE_SECONDS = 45 * 60

_ACTIVE = "active"
_COMPLETED = "completed"
_PENDING = "pending"
_DONE = "done"
_SKIPPED = "skipped"
_FAILED = "failed"


def state_db_path() -> str:
    return str(os.getenv("POOL_REANALYSIS_STATE_PATH") or DEFAULT_STATE_PATH)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _resolve(db_path: Optional[str]) -> str:
    return str(db_path or state_db_path())


def _connect(db_path: Optional[str] = None) -> sqlite3.Connection:
    path = Path(_resolve(db_path))
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def ensure_schema(db_path: Optional[str] = None) -> None:
    with _connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS reanalysis_cycle (
                cycle_id TEXT PRIMARY KEY,
                started_at TEXT NOT NULL,
                completed_at TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                universe_size INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS reanalysis_queue (
                cycle_id TEXT NOT NULL,
                code TEXT NOT NULL,
                seq INTEGER NOT NULL,
                origin TEXT NOT NULL DEFAULT 'full',
                status TEXT NOT NULL DEFAULT 'pending',
                attempts INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT,
                last_error TEXT,
                PRIMARY KEY (cycle_id, code)
            );
            CREATE INDEX IF NOT EXISTS idx_reanalysis_order
                ON reanalysis_queue(cycle_id, status, seq);
            """
        )
        # 并发触发（定时器 + 手工运行）可能留下多个 active 周期；只保留最新一个。
        conn.execute(
            "DELETE FROM reanalysis_queue WHERE cycle_id IN ("
            "  SELECT cycle_id FROM reanalysis_cycle WHERE status = 'active' "
            "  ORDER BY started_at DESC LIMIT -1 OFFSET 1"
            ")"
        )
        conn.execute(
            "DELETE FROM reanalysis_cycle WHERE status = 'active' AND cycle_id NOT IN ("
            "  SELECT cycle_id FROM reanalysis_cycle WHERE status = 'active' "
            "  ORDER BY started_at DESC LIMIT 1"
            ")"
        )
        # 数据库层兜底：同一时刻最多只有一个 active 周期。
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_reanalysis_single_active "
            "ON reanalysis_cycle(status) WHERE status = 'active'"
        )


def normalize_codes(codes: Iterable[str]) -> List[str]:
    """去空、去重、统一成池库的规范化代码键（保持入参顺序）。"""
    ordered: List[str] = []
    seen = set()
    for raw in codes or []:
        text = str(raw or "").strip().upper()
        if not text:
            continue
        key = pool_code_key(text) or text
        if key in seen:
            continue
        seen.add(key)
        ordered.append(key)
    return ordered


def _latest_report_dates(codes: Iterable[str]) -> Dict[str, datetime]:
    """一次查询拿到候选代码在池内的最新报告时间；读不到时返回空表。"""
    wanted = set(normalize_codes(codes))
    if not wanted:
        return {}
    dates: Dict[str, datetime] = {}
    try:
        manager = DatabaseManager.get_global_instance()
        with manager.get_session() as session:
            rows = session.query(PoolAnalysis.stock_code, PoolAnalysis.generated_at).all()
    except Exception as exc:  # noqa: BLE001 - 状态机不能因为池库异常而不可用
        logger.warning("[pool-reanalysis] 读取池内报告时间失败: %s", exc)
        return {}
    for stock_code, generated_at in rows:
        if not generated_at:
            continue
        key = pool_code_key(stock_code) or str(stock_code or "").strip().upper()
        if key not in wanted:
            continue
        current = dates.get(key)
        if current is None or generated_at > current:
            dates[key] = generated_at
    return dates


def order_oldest_first(
    codes: Iterable[str], report_dates: Optional[Dict[str, datetime]] = None
) -> List[str]:
    """池内报告最旧优先；池里还没有报告的排最前（补缺优先）。"""
    ordered = normalize_codes(codes)
    dates = report_dates if report_dates is not None else _latest_report_dates(ordered)
    missing = [code for code in ordered if code not in dates]
    present = [code for code in ordered if code in dates]
    present.sort(key=lambda code: (dates[code], code))
    return missing + present


def start_or_resume_cycle(
    codes: Iterable[str],
    *,
    db_path: Optional[str] = None,
    report_dates: Optional[Dict[str, datetime]] = None,
) -> Dict[str, Any]:
    """返回当前活动周期；没有则按最旧优先建一轮，并把新代码补进现有周期。"""
    ensure_schema(db_path)
    normalized = normalize_codes(codes)
    conn = _connect(db_path)
    try:
        # BEGIN IMMEDIATE 先拿写锁：定时器与手工运行同时启动时也只能建一个周期。
        conn.execute("BEGIN IMMEDIATE")
        active = conn.execute(
            "SELECT cycle_id, started_at, universe_size FROM reanalysis_cycle "
            "WHERE status = ? ORDER BY started_at DESC LIMIT 1",
            (_ACTIVE,),
        ).fetchone()
        if active is not None:
            cycle_id = active["cycle_id"]
            existing = {
                row["code"]
                for row in conn.execute(
                    "SELECT code FROM reanalysis_queue WHERE cycle_id = ?", (cycle_id,)
                ).fetchall()
            }
            additions = [code for code in normalized if code not in existing]
            if additions:
                max_seq = conn.execute(
                    "SELECT COALESCE(MAX(seq), 0) FROM reanalysis_queue WHERE cycle_id = ?",
                    (cycle_id,),
                ).fetchone()[0]
                now = _now()
                conn.executemany(
                    "INSERT INTO reanalysis_queue "
                    "(cycle_id, code, seq, origin, status, attempts, updated_at) "
                    "VALUES (?, ?, ?, 'full', ?, 0, ?)",
                    [
                        (cycle_id, code, max_seq + index, _PENDING, now)
                        for index, code in enumerate(additions, start=1)
                    ],
                )
                conn.execute(
                    "UPDATE reanalysis_cycle SET universe_size = ? WHERE cycle_id = ?",
                    (len(existing) + len(additions), cycle_id),
                )
            conn.commit()
            return {
                "cycle_id": cycle_id,
                "created": False,
                "started_at": active["started_at"],
                "appended": len(additions),
            }

        ordered = order_oldest_first(normalized, report_dates)
        if not ordered:
            conn.commit()
            return {"cycle_id": None, "created": False, "started_at": None, "appended": 0}
        cycle_id = f"{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}"
        started_at = _now()
        conn.execute(
            "INSERT INTO reanalysis_cycle (cycle_id, started_at, status, universe_size) "
            "VALUES (?, ?, ?, ?)",
            (cycle_id, started_at, _ACTIVE, len(ordered)),
        )
        conn.executemany(
            "INSERT INTO reanalysis_queue "
            "(cycle_id, code, seq, origin, status, attempts, updated_at) "
            "VALUES (?, ?, ?, 'full', ?, 0, ?)",
            [
                (cycle_id, code, seq, _PENDING, started_at)
                for seq, code in enumerate(ordered, start=1)
            ],
        )
        conn.commit()
        return {
            "cycle_id": cycle_id,
            "created": True,
            "started_at": started_at,
            "appended": len(ordered),
        }
    finally:
        conn.close()


def insert_incremental(
    codes: Iterable[str],
    *,
    db_path: Optional[str] = None,
    report_dates: Optional[Dict[str, datetime]] = None,
) -> List[str]:
    """把不在当前周期队列里的新标的插到队首（最新报告优先），返回插入的代码。"""
    ensure_schema(db_path)
    with _connect(db_path) as conn:
        active = conn.execute(
            "SELECT cycle_id FROM reanalysis_cycle WHERE status = ? "
            "ORDER BY started_at DESC LIMIT 1",
            (_ACTIVE,),
        ).fetchone()
        if active is None:
            return []
        cycle_id = active["cycle_id"]
        existing = {
            row["code"]
            for row in conn.execute(
                "SELECT code FROM reanalysis_queue WHERE cycle_id = ?", (cycle_id,)
            ).fetchall()
        }
        additions = [code for code in normalize_codes(codes) if code not in existing]
        if not additions:
            return []
        dates = report_dates if report_dates is not None else _latest_report_dates(additions)
        # 没有报告的补缺优先，其余按报告时间从新到旧（增量只追最新数据）。
        additions.sort(key=lambda code: (code not in dates, dates.get(code, datetime.min)))
        additions.reverse()
        min_seq = conn.execute(
            "SELECT COALESCE(MIN(seq), 0) FROM reanalysis_queue WHERE cycle_id = ?",
            (cycle_id,),
        ).fetchone()[0]
        now = _now()
        conn.executemany(
            "INSERT INTO reanalysis_queue "
            "(cycle_id, code, seq, origin, status, attempts, updated_at) "
            "VALUES (?, ?, ?, 'incremental', ?, 0, ?)",
            [
                (cycle_id, code, min_seq - index, _PENDING, now)
                for index, code in enumerate(additions, start=1)
            ],
        )
        conn.execute(
            "UPDATE reanalysis_cycle SET universe_size = universe_size + ? WHERE cycle_id = ?",
            (len(additions), cycle_id),
        )
        return additions


def pending_codes(
    limit: int, *, origin: Optional[str] = None, db_path: Optional[str] = None
) -> List[str]:
    """按队列顺序取待处理代码；origin 为空表示全量+增量都取。"""
    ensure_schema(db_path)
    sql = (
        "SELECT q.code FROM reanalysis_queue q "
        "WHERE q.cycle_id = ("
        "  SELECT cycle_id FROM reanalysis_cycle WHERE status = ? "
        "  ORDER BY started_at DESC LIMIT 1"
        ") AND q.status = ?"
    )
    params: List[Any] = [_ACTIVE, _PENDING]
    if origin:
        sql += " AND q.origin = ?"
        params.append(origin)
    sql += " ORDER BY q.seq ASC LIMIT ?"
    params.append(max(1, int(limit)))
    with _connect(db_path) as conn:
        return [row["code"] for row in conn.execute(sql, params).fetchall()]


def _mark(
    code: str,
    status: str,
    *,
    error: Optional[str] = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    db_path: Optional[str] = None,
) -> None:
    key = pool_code_key(str(code or "").strip().upper()) or str(code or "").strip().upper()
    ensure_schema(db_path)
    with _connect(db_path) as conn:
        active = conn.execute(
            "SELECT cycle_id FROM reanalysis_cycle WHERE status = ? "
            "ORDER BY started_at DESC LIMIT 1",
            (_ACTIVE,),
        ).fetchone()
        if active is None:
            return
        row = conn.execute(
            "SELECT attempts FROM reanalysis_queue WHERE cycle_id = ? AND code = ?",
            (active["cycle_id"], key),
        ).fetchone()
        if row is None:
            return
        attempts = int(row["attempts"] or 0) + 1
        next_status = status
        if status == _FAILED and attempts < max(1, int(max_attempts)):
            # 失败不丢弃：留在 pending 里等下一分段重试，超过上限才终结。
            next_status = _PENDING
        conn.execute(
            "UPDATE reanalysis_queue SET status = ?, attempts = ?, updated_at = ?, "
            "last_error = ? WHERE cycle_id = ? AND code = ?",
            (
                next_status,
                attempts,
                _now(),
                (error or "")[:500] or None,
                active["cycle_id"],
                key,
            ),
        )


def mark_done(code: str, *, db_path: Optional[str] = None) -> None:
    _mark(code, _DONE, db_path=db_path)


def mark_skipped(code: str, *, reason: str = "", db_path: Optional[str] = None) -> None:
    _mark(code, _SKIPPED, error=reason, db_path=db_path)


def mark_failed(
    code: str, *, error: str = "", max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    db_path: Optional[str] = None,
) -> None:
    _mark(code, _FAILED, error=error, max_attempts=max_attempts, db_path=db_path)


def progress(db_path: Optional[str] = None) -> Dict[str, Any]:
    ensure_schema(db_path)
    with _connect(db_path) as conn:
        cycle = conn.execute(
            "SELECT cycle_id, started_at, universe_size FROM reanalysis_cycle "
            "WHERE status = ? ORDER BY started_at DESC LIMIT 1",
            (_ACTIVE,),
        ).fetchone()
        if cycle is None:
            return {"cycle_id": None, "started_at": None, "total": 0, "done": 0,
                    "skipped": 0, "failed": 0, "pending": 0, "attempts": 0}
        rows = conn.execute(
            "SELECT status, COUNT(*) AS n, COALESCE(SUM(attempts), 0) AS attempts "
            "FROM reanalysis_queue WHERE cycle_id = ? GROUP BY status",
            (cycle["cycle_id"],),
        ).fetchall()
        total_row = conn.execute(
            "SELECT COUNT(*) AS n FROM reanalysis_queue WHERE cycle_id = ?",
            (cycle["cycle_id"],),
        ).fetchone()
    counts = {row["status"]: int(row["n"]) for row in rows}
    attempts = sum(int(row["attempts"] or 0) for row in rows)
    return {
        "cycle_id": cycle["cycle_id"],
        "started_at": cycle["started_at"],
        "total": int(total_row["n"]),
        "done": counts.get(_DONE, 0),
        "skipped": counts.get(_SKIPPED, 0),
        "failed": counts.get(_FAILED, 0),
        "pending": counts.get(_PENDING, 0),
        "attempts": attempts,
    }


def verify_integrity(db_path: Optional[str] = None) -> Dict[str, Any]:
    """校验队列完整性：行数/去重数/状态数必须自洽。"""
    ensure_schema(db_path)
    stats = progress(db_path)
    if not stats["cycle_id"]:
        return {"ok": True, "reason": "no_active_cycle", **stats}
    with _connect(db_path) as conn:
        distinct_row = conn.execute(
            "SELECT COUNT(DISTINCT code) AS n FROM reanalysis_queue WHERE cycle_id = ?",
            (stats["cycle_id"],),
        ).fetchone()
        status_sum = stats["done"] + stats["skipped"] + stats["failed"] + stats["pending"]
    ok = int(distinct_row["n"]) == stats["total"] and status_sum == stats["total"]
    return {"ok": ok, **stats}


def complete_if_done(db_path: Optional[str] = None) -> bool:
    """当前周期没有待处理项时收口，下一次运行会自动开启新一轮。"""
    stats = progress(db_path)
    if not stats["cycle_id"] or stats["pending"] > 0:
        return False
    with _connect(db_path) as conn:
        conn.execute(
            "UPDATE reanalysis_cycle SET status = ?, completed_at = ? WHERE cycle_id = ?",
            (_COMPLETED, _now(), stats["cycle_id"]),
        )
    return True


def report_is_fresh_since(code: str, started_at: Optional[str]) -> bool:
    """池内报告是否在周期开始后更新过（是则本轮无需重复分析）。"""
    if not started_at:
        return False
    try:
        from src.services.pool_analysis_cache import get_pool_report

        report = get_pool_report(code)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[pool-reanalysis] 检查报告新鲜度失败 %s: %s", code, exc)
        return False
    generated = (report or {}).get("generated_at")
    if not generated:
        return False
    try:
        generated_at = datetime.fromisoformat(str(generated)).replace(tzinfo=None)
        cycle_started = datetime.fromisoformat(str(started_at)).replace(tzinfo=None)
    except ValueError:
        return False
    return generated_at >= cycle_started


def _read_lock_pid(lock_path: str) -> Optional[int]:
    """读取锁文件首行的 PID；内容缺失或损坏时返回 None。"""
    try:
        with open(lock_path, "r", encoding="utf-8", errors="replace") as fh:
            head = fh.read(32).split(" ", 1)[0]
        pid = int(head)
    except (OSError, ValueError):
        return None
    return pid if pid > 0 else None


def _pid_alive(pid: Optional[int]) -> Optional[bool]:
    """判断锁持有进程是否存活；无法判断时返回 None，交给 stale 兜底。"""
    if pid is None or os.name == "nt":
        # Windows 上 os.kill(pid, 0) 会终止目标进程，因此不做存活探测。
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None
    return True


def acquire_run_lock(
    db_path: Optional[str] = None, *, stale_seconds: Optional[float] = None
) -> Optional[int]:
    """跨平台单实例锁；返回文件描述符，拿不到返回 None。

    锁文件记录 ``<pid> <时间>``。除按 mtime 的 stale 判定外，还会在 POSIX 上探测
    持有进程是否存活：持有者异常退出（含 SIGSEGV/SIGKILL 这类不走 atexit 的情况）
    时立即回收，避免遗留锁把后续触发全部挡住。
    """
    lock_path = f"{_resolve(db_path)}.lock"
    Path(lock_path).parent.mkdir(parents=True, exist_ok=True)
    stale = float(
        stale_seconds
        if stale_seconds is not None
        else os.getenv("POOL_REANALYSIS_LOCK_STALE_SECONDS") or DEFAULT_LOCK_STALE_SECONDS
    )

    def _create() -> Optional[int]:
        try:
            return os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return None
        except OSError as exc:
            logger.warning("[pool-reanalysis] 创建运行锁失败: %s", exc)
            return None

    fd = _create()
    if fd is None:
        orphaned = _pid_alive(_read_lock_pid(lock_path)) is False
        try:
            age = time.time() - os.path.getmtime(lock_path)
        except OSError:
            return None
        if not orphaned and age < stale:
            return None
        if orphaned:
            logger.warning("[pool-reanalysis] 回收失主运行锁（持有进程已退出）: %s", lock_path)
        try:
            os.remove(lock_path)
        except OSError:
            return None
        fd = _create()
    if fd is None:
        return None
    try:
        os.write(fd, f"{os.getpid()} {_now()}".encode("utf-8"))
    except OSError:
        pass
    return fd


def release_run_lock(fd: Optional[int], db_path: Optional[str] = None) -> None:
    lock_path = f"{_resolve(db_path)}.lock"
    if fd is not None:
        try:
            os.close(fd)
        except OSError:
            pass
    try:
        os.remove(lock_path)
    except OSError:
        pass
