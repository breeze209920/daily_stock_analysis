# -*- coding: utf-8 -*-
"""P2-2 守卫：独立 SQLite 连接收敛到 ``src.db.sqlite_connect.connect_sqlite``。

两道防线：
1. 静态扫描：``src/`` 下除白名单外不得再出现裸 ``sqlite3.connect(...)``；
2. 行为契约：``connect_sqlite`` 的只读 URI、``row_factory``、PRAGMA 执行与容错、
   父目录创建等语义与迁移前逐处写法等价。
"""

from __future__ import annotations

import ast
import pathlib
import sqlite3

import pytest

from src.db.sqlite_connect import connect_sqlite

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"

#: 允许直接 ``sqlite3.connect`` 的文件及理由：
#: - ``src/db/sqlite_connect.py``：统一入口自身；
#: - ``src/stock_platform/user_data.py``：``backup()`` 备份复制（源库 + 临时目标库成对打开），
#:   不是台账/缓存的读写连接，不适用统一口径。
ALLOWED_AD_HOC_CONNECT = {
    "src/db/sqlite_connect.py",
    "src/stock_platform/user_data.py",
}


def _iter_ad_hoc_sqlite_connect() -> list[tuple[str, int]]:
    hits: list[tuple[str, int]] = []
    for path in sorted(SRC_DIR.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(REPO_ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if (
                isinstance(func, ast.Attribute)
                and func.attr == "connect"
                and isinstance(func.value, ast.Name)
                and func.value.id == "sqlite3"
            ):
                hits.append((rel, node.lineno))
    return hits


def test_no_ad_hoc_sqlite_connect_in_src() -> None:
    offenders = [
        f"{rel}:{lineno}"
        for rel, lineno in _iter_ad_hoc_sqlite_connect()
        if rel not in ALLOWED_AD_HOC_CONNECT
    ]
    assert not offenders, (
        "发现绕过 src.db.sqlite_connect.connect_sqlite 的裸 sqlite3.connect："
        f"{offenders}；请改用统一入口（只读传 readonly=True，PRAGMA 走 pragmas=...）。"
    )


def _seed(path: pathlib.Path, value: str = "hello") -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS t (k INTEGER PRIMARY KEY, v TEXT)")
        conn.execute("INSERT OR REPLACE INTO t (k, v) VALUES (1, ?)", (value,))
        conn.commit()
    finally:
        conn.close()


def test_read_write_connection_creates_and_round_trips(tmp_path: pathlib.Path) -> None:
    db = tmp_path / "rw.db"
    conn = connect_sqlite(db)
    try:
        conn.execute("CREATE TABLE t (v TEXT)")
        conn.execute("INSERT INTO t (v) VALUES ('x')")
        conn.commit()
        assert conn.execute("SELECT v FROM t").fetchone()[0] == "x"
    finally:
        conn.close()


def test_readonly_does_not_create_missing_file(tmp_path: pathlib.Path) -> None:
    missing = tmp_path / "missing.db"
    with pytest.raises(sqlite3.OperationalError):
        connect_sqlite(missing, readonly=True, row_factory=True)
    assert not missing.exists()


def test_readonly_rejects_writes_and_sets_row_factory(tmp_path: pathlib.Path) -> None:
    db = tmp_path / "ro.db"
    _seed(db)
    conn = connect_sqlite(db, timeout=5, readonly=True, row_factory=True)
    try:
        row = conn.execute("SELECT k, v FROM t").fetchone()
        assert isinstance(row, sqlite3.Row)
        assert (row["k"], row["v"]) == (1, "hello")
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("INSERT INTO t (k, v) VALUES (2, 'nope')")
    finally:
        conn.close()


def test_readonly_handles_path_with_space(tmp_path: pathlib.Path) -> None:
    folder = tmp_path / "dir with space"
    folder.mkdir()
    db = folder / "a b.db"
    _seed(db)
    conn = connect_sqlite(db, readonly=True, row_factory=True)
    try:
        assert conn.execute("SELECT v FROM t").fetchone()["v"] == "hello"
    finally:
        conn.close()


def test_readonly_relative_uri_escapes_reserved_path_characters(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    folder = pathlib.Path("dir #1")
    folder.mkdir()
    db = folder / "daily bars.db"
    _seed(db)

    conn = connect_sqlite(db, readonly=True, row_factory=True)
    try:
        assert conn.execute("SELECT v FROM t").fetchone()["v"] == "hello"
    finally:
        conn.close()


def test_pragmas_are_applied(tmp_path: pathlib.Path) -> None:
    db = tmp_path / "wal.db"
    conn = connect_sqlite(
        db,
        row_factory=True,
        pragmas=("PRAGMA journal_mode=WAL", "PRAGMA synchronous=NORMAL"),
    )
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert int(conn.execute("PRAGMA synchronous").fetchone()[0]) == 1  # NORMAL
    finally:
        conn.close()


def test_pragma_error_swallowed_only_when_ignored(tmp_path: pathlib.Path) -> None:
    db = tmp_path / "ro_pragma.db"
    _seed(db)
    # 只读连接上设置 WAL 会报错：迁移前的 try/except sqlite3.Error 口径 = ignore_pragma_errors=True
    conn = connect_sqlite(
        db,
        readonly=True,
        pragmas=("PRAGMA journal_mode=WAL",),
        ignore_pragma_errors=True,
    )
    conn.close()

    with pytest.raises(sqlite3.OperationalError):
        connect_sqlite(
            db,
            readonly=True,
            pragmas=("PRAGMA journal_mode=WAL",),
            ignore_pragma_errors=False,
        )


def test_ensure_parent_creates_missing_directory(tmp_path: pathlib.Path) -> None:
    db = tmp_path / "nested" / "deep" / "ledger.db"
    conn = connect_sqlite(db, ensure_parent=True, row_factory=True)
    try:
        conn.execute("CREATE TABLE t (v TEXT)")
        conn.commit()
    finally:
        conn.close()
    assert db.exists()
