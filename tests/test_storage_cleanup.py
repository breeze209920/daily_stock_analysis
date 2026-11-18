# -*- coding: utf-8 -*-
"""``DatabaseManager.cleanup_old_data`` 的逐表事务隔离语义。

回归：三张表原先共用同一个 session/事务，某张表失败时在循环里 ``session.rollback()``
会把**此前已成功的 DELETE 一起回滚**，而循环继续、末尾照常 ``commit()`` —— 最终清掉
哪几张表取决于失败发生在第几张，结果不确定。
"""

import datetime
import sqlite3
import time
from pathlib import Path

import pytest
from sqlalchemy import text

from src.storage import DatabaseManager


def _insert_analysis_row(db: DatabaseManager, created_at: datetime.datetime) -> None:
    with db.session_scope() as session:
        session.execute(
            text("INSERT INTO analysis_history (code, created_at) VALUES ('600519', :created_at)"),
            {"created_at": created_at.strftime("%Y-%m-%d %H:%M:%S")},
        )


def _count(db: DatabaseManager, table: str) -> int:
    with db.session_scope() as session:
        return int(session.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar() or 0)


def test_one_table_failure_does_not_discard_other_tables_cleanup(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """某张表清理失败只应跳过它自己，不得把同批已成功的清理一起回滚。"""
    # cleanup_old_data 开头有 10s 延迟，测试里去掉。
    monkeypatch.setattr(time, "sleep", lambda *_: None)
    DatabaseManager._instance = None

    db = DatabaseManager(db_url=f"sqlite:///{tmp_path / 'cleanup.db'}")
    _insert_analysis_row(db, datetime.datetime.now() - datetime.timedelta(days=200))
    assert _count(db, "analysis_history") == 1

    # 让循环里**最后**一张表失败（表不存在 → DELETE 报错）。破坏点排在成功表之后，
    # 正是「后一张表的回滚吞掉前一张表成果」这个缺陷的触发顺序。
    with db.session_scope() as session:
        session.execute(text("DROP TABLE llm_usage"))

    db.cleanup_old_data()

    assert _count(db, "analysis_history") == 0, "前一张表的清理结果被后一张表的失败回滚掉了"


def test_cleanup_threshold_shares_the_column_time_domain(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """清理阈值必须与列的时间域一致（本地 naive），否则 90 天窗口整体偏移一个时区差。

    三张表的时间列都由 ``default=datetime.now``（本地 naive）写入，而 SQLite 的
    ``datetime('now')`` 是 UTC —— 在 Asia/Shanghai 下阈值晚 8 小时，本该清理的行会
    多留 8 小时。
    """
    monkeypatch.setattr(time, "sleep", lambda *_: None)
    DatabaseManager._instance = None

    db = DatabaseManager(db_url=f"sqlite:///{tmp_path / 'cleanup_tz.db'}")
    now = datetime.datetime.now()
    older_than_90d = now - datetime.timedelta(days=90, hours=2)
    newer_than_90d = now - datetime.timedelta(days=90) + datetime.timedelta(hours=2)
    _insert_analysis_row(db, older_than_90d)
    _insert_analysis_row(db, newer_than_90d)
    assert _count(db, "analysis_history") == 2

    db.cleanup_old_data()

    assert _count(db, "analysis_history") == 1, (
        "90 天边界没有按本地时间域判定：UTC 阈值比本地阈值早 8 小时，"
        "刚过 90 天的行会被漏掉"
    )
    with db.session_scope() as session:
        remaining = str(session.execute(text("SELECT created_at FROM analysis_history")).scalar())
    assert remaining.startswith(newer_than_90d.strftime("%Y-%m-%d %H:%M")), (
        f"留下来的应是未满 90 天的那一行，实际是 {remaining}"
    )


def test_backtest_results_fk_is_on_delete_cascade(tmp_path) -> None:
    """``backtest_results.analysis_history_id`` 必须是 ON DELETE CASCADE。

    背景：``cleanup_old_data`` 清理过期 ``analysis_history`` 时，旧库的 FK 是 ``NO ACTION``，
    只要还有一条 ``backtest_results`` 引用到父行就会抛 ``FOREIGN KEY constraint failed``
    并跳过整个表的清理 —— 这就是 2026-11-18 看到的告警。级联保证删父行时子行自动跟随。
    """
    db_path = tmp_path / "fk_check.db"
    DatabaseManager._instance = None
    db = DatabaseManager(db_url=f"sqlite:///{db_path}")

    with db.session_scope() as session:
        rows = session.execute(
            text("PRAGMA foreign_key_list(backtest_results)")
        ).fetchall()
    # PRAGMA foreign_key_list 列顺序：
    # (id, seq, table=父表, from=子表列名, to=父表列名, on_update, on_delete, match)
    analysis_fk = next((row for row in rows if row[2] == "analysis_history"), None)
    assert analysis_fk is not None, "backtest_results 应有一个指向 analysis_history 的 FK"
    assert str(analysis_fk[6]).upper() == "CASCADE", (
        f"on_delete 应为 CASCADE，实际是 {analysis_fk[6]!r}"
    )


def test_cleanup_does_not_throw_when_backtest_results_references_old_parent(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """清理过期 analysis_history 时，即使 backtest_results 还有子行也应成功（级联兜底）。"""
    monkeypatch.setattr(time, "sleep", lambda *_: None)

    db_path = tmp_path / "fk_cleanup.db"
    # 用原生 sqlite3 先建一个「只有 analysis_history」的库（模拟没走完整迁移的情况），
    # 再用 DatabaseManager 打开，让 _ensure_backtest_results_cascade_fk 补级联。
    raw = sqlite3.connect(str(db_path))
    raw.execute(
        "CREATE TABLE analysis_history (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "code VARCHAR(10), created_at DATETIME)"
    )
    raw.execute(
        "CREATE TABLE backtest_results ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "analysis_history_id INTEGER NOT NULL REFERENCES analysis_history(id), "
        "code VARCHAR(10) NOT NULL, "
        "eval_window_days INTEGER NOT NULL DEFAULT 10, "
        "engine_version VARCHAR(16) NOT NULL DEFAULT 'v1', "
        "eval_status VARCHAR(16) NOT NULL DEFAULT 'pending', "
        "evaluated_at DATETIME, created_at DATETIME)"
    )
    older = datetime.datetime.now() - datetime.timedelta(days=200)
    raw.execute("INSERT INTO analysis_history (code, created_at) VALUES ('600519', ?)",
                (older.strftime("%Y-%m-%d %H:%M:%S"),))
    raw.execute(
        "INSERT INTO backtest_results "
        "(analysis_history_id, code, eval_window_days, engine_version, eval_status) "
        "VALUES (1, '600519', 10, 'v1', 'pending')"
    )
    raw.commit(); raw.close()

    # 显式重置单例，避免前序测试的残留连接/引擎影响本次验证
    DatabaseManager._instance = None
    db = DatabaseManager(db_url=f"sqlite:///{db_path}")
    # 关键：级联迁移后，即使有子行，删父行也不报错
    db.cleanup_old_data()

    assert _count(db, "analysis_history") == 0, "过期 analysis_history 应被清理"
    assert _count(db, "backtest_results") == 0, "子行应被级联删除"

