# -*- coding: utf-8 -*-
"""独立 SQLite 台账的公共底座。

三个台账（kronos 次日四价 / 次日融合 / 打板涨停概率）各自维护一份独立 SQLite
文件，连接、滚动清理和数值规整却是逐字相同的。这里把这些**无业务语义**的部分
抽出来，子类只保留 schema、列迁移、路径与保留天数等业务配置。

设计约束（与抽取前逐字等价）：
- ``connect_ledger`` 保持 mkdir → connect(timeout=10) → row_factory → WAL →
  executescript(schema) → 可选列迁移 的顺序；不改写 PRAGMA，也不新增连接参数。
- ``prune_ledger`` 保持 ``days <= 0`` 直接返回 0、按 ``as_of_date < cutoff``
  删除、``rowcount or 0``、仅在自持连接时关闭的行为；基准日可注入（兼容测试
  夹具把 ``date.today`` 固定到历史日期的做法）。
- ``round_number`` 保持 ``float()`` 转换、None/NaN 返回 None、其余 round 的
  语义；不排除 bool（与既有台账行为一致）。
"""
from __future__ import annotations

import re
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Optional

from src.db.sqlite_connect import connect_sqlite

_SAFE_TABLE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def connect_ledger(
    path: Path,
    schema: str,
    *,
    ensure_columns: Optional[Callable[[sqlite3.Connection], None]] = None,
) -> sqlite3.Connection:
    """按台账统一口径建立连接并初始化表结构。"""
    path = Path(path)
    conn = connect_sqlite(
        path,
        timeout=10,
        row_factory=True,
        ensure_parent=True,
        pragmas=("PRAGMA journal_mode=WAL",),
    )
    conn.executescript(schema)
    if ensure_columns is not None:
        ensure_columns(conn)
    return conn


def prune_ledger(
    *,
    table: str,
    keep_days: Optional[int],
    default_days: int,
    connect: Callable[[], sqlite3.Connection],
    conn: Optional[sqlite3.Connection] = None,
    today: Optional[Any] = None,
) -> int:
    """滚动删除 ``as_of_date`` 早于保留窗口的行，返回删除条数。

    ``today`` 可以是 ``date`` 实例或返回 ``date`` 的可调用对象；后者用于兼容
    台账模块里可 monkeypatch 的 ``_today()`` 时钟。
    """
    if not _SAFE_TABLE.match(table):
        raise ValueError(f"unsafe ledger table name: {table!r}")
    days = default_days if keep_days is None else int(keep_days)
    if days <= 0:
        return 0
    base_day = today() if callable(today) else (today or date.today())
    cutoff = (base_day - timedelta(days=days)).isoformat()
    own = conn is None
    conn = conn or connect()
    try:
        cur = conn.execute(f"DELETE FROM {table} WHERE as_of_date < ?", (cutoff,))
        conn.commit()
        return cur.rowcount or 0
    finally:
        if own:
            conn.close()


def round_number(value: Any, digits: int = 3) -> Optional[float]:
    """台账数值规整：非法值与 NaN 记 None，其余按指定精度 round。"""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if f != f:
        return None
    return round(f, digits)
