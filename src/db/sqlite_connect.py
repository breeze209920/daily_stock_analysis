# -*- coding: utf-8 -*-
"""独立 SQLite 文件连接的统一入口。

背景
----
仓库里有十余处台账/缓存库各自 ``sqlite3.connect(...)``，timeout、``row_factory``、
WAL 等口径散落在各服务模块里。P2-2 把这些「连接建立 + 可选只读 URI + 可选 PRAGMA」
收敛为一个纯函数，调用方显式传参，行为与逐处写法逐字等价：

- ``readonly=True`` 走 ``mode=ro`` URI：不创建文件、不刷新 mtime（只读查询不会
  触发 WAL 检查点，避免每次请求改写文件时间戳导致全量重扫）；
- ``row_factory=True`` 设置 ``sqlite3.Row``；
- ``pragmas`` 按声明顺序执行；``ignore_pragma_errors=True`` 时吞掉 ``sqlite3.Error``
  （与原先 ``try: conn.execute("PRAGMA journal_mode=WAL") except sqlite3.Error: pass``
  的兜底一致，例如只读库上设置 WAL 会报错但不影响读取）；
- ``ensure_parent=True`` 先创建父目录。

不改变任何 timeout 默认值（sqlite3 默认 5.0s）、不改变 PRAGMA 顺序、不改变
连接是否设置 ``row_factory``——这些由调用方按原样显式传入。
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Iterable, Union

PathLike = Union[str, os.PathLike]


def _connect_target(path: PathLike, *, readonly: bool) -> tuple[str, bool]:
    """返回 ``(sqlite3.connect 的首参, 是否 uri=True)``。

    只读连接统一解析为绝对路径并走 ``Path.as_uri()``，正确转义空格与 URI 保留字符；
    避免相对路径中的 ``?``/``#`` 被 URI 解析器误认为参数或片段。
    """
    if not readonly:
        return os.fspath(path), False
    candidate = Path(os.fspath(path)).resolve()
    return f"{candidate.as_uri()}?mode=ro", True


def connect_sqlite(
    path: PathLike,
    *,
    timeout: float = 5.0,
    readonly: bool = False,
    row_factory: bool = False,
    pragmas: Iterable[str] = (),
    ignore_pragma_errors: bool = False,
    ensure_parent: bool = False,
) -> sqlite3.Connection:
    """按统一口径打开独立 SQLite 文件并应用可选 PRAGMA。"""
    if ensure_parent:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    target, use_uri = _connect_target(path, readonly=readonly)
    if use_uri:
        conn = sqlite3.connect(target, uri=True, timeout=timeout)
    else:
        conn = sqlite3.connect(target, timeout=timeout)
    if row_factory:
        conn.row_factory = sqlite3.Row
    if pragmas:
        _apply_pragmas(conn, pragmas, ignore_errors=ignore_pragma_errors)
    return conn


def _apply_pragmas(
    conn: sqlite3.Connection, pragmas: Iterable[str], *, ignore_errors: bool
) -> None:
    for statement in pragmas:
        try:
            conn.execute(statement)
        except sqlite3.Error:
            if not ignore_errors:
                raise


__all__ = ["connect_sqlite"]
