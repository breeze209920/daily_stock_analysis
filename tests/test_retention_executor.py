# -*- coding: utf-8 -*-
"""P1-6 数据保留归档执行器测试（隔离临时库，验证先归档后删除与 fail-safe）。"""

from __future__ import annotations

import sqlite3

import pytest

from src.services import retention_executor as re_exec


def _make_db(path, expired_rows=5, fresh_rows=3):
    conn = sqlite3.connect(path)
    for t, col in re_exec.RETENTION_TABLES:
        conn.execute(f"CREATE TABLE {t} (id INTEGER PRIMARY KEY, {col} TEXT, payload TEXT)")
        for i in range(expired_rows):
            conn.execute(
                f"INSERT INTO {t} ({col}, payload) VALUES (datetime('now','localtime','-120 days'), ?)",
                (f"old-{t}-{i}",),
            )
        for i in range(fresh_rows):
            conn.execute(
                f"INSERT INTO {t} ({col}, payload) VALUES (datetime('now','localtime'), ?)",
                (f"new-{t}-{i}",),
            )
    conn.commit()
    conn.close()


def _counts(path):
    conn = sqlite3.connect(path)
    out = {}
    for t, _ in re_exec.RETENTION_TABLES:
        try:
            out[t] = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        except sqlite3.Error:
            out[t] = None
    conn.close()
    return out


def test_dry_run_default_does_not_write_or_archive(tmp_path):
    db = tmp_path / "m.db"
    _make_db(db)
    before = _counts(db)
    res = re_exec.execute_retention(db_path=db, archive_dir=tmp_path / "arch")
    assert res["dry_run"] is True
    assert res["total_expired_rows"] == 5 * 3
    assert res["total_deleted"] == 0
    assert _counts(db) == before
    assert not (tmp_path / "arch").exists()


def test_apply_requires_confirm_and_min_days(tmp_path):
    db = tmp_path / "m.db"
    _make_db(db)
    with pytest.raises(ValueError, match="confirm"):
        re_exec.execute_retention(db_path=db, apply=True, confirm="wrong")
    with pytest.raises(ValueError):
        re_exec.plan_retention(retention_days=0, db_path=db)
    with pytest.raises(ValueError):
        re_exec.plan_retention(retention_days=6, db_path=db)
    assert _counts(db)["analysis_history"] == 8


def test_apply_archives_then_deletes_in_batches(tmp_path):
    db = tmp_path / "m.db"
    _make_db(db, expired_rows=5, fresh_rows=3)
    arch_dir = tmp_path / "arch"
    res = re_exec.execute_retention(
        db_path=db,
        apply=True,
        confirm=re_exec.APPLY_CONFIRM_TOKEN,
        batch_size=2,
        archive_dir=arch_dir,
    )
    assert res["dry_run"] is False
    assert res["total_deleted"] == 15
    assert res["total_archived"] == 15
    assert _counts(db) == {"analysis_history": 3, "intelligence_items": 3, "llm_usage": 3}

    # 归档库完整保存被删行（含 payload 校验）
    arch_db = arch_dir / "analysis_history.archive.db"
    assert arch_db.is_file()
    conn = sqlite3.connect(arch_db)
    payloads = {r[0] for r in conn.execute("SELECT payload FROM analysis_history").fetchall()}
    conn.close()
    assert payloads == {f"old-analysis_history-{i}" for i in range(5)}

    # 未过期行一条不少
    conn = sqlite3.connect(db)
    fresh = [r[0] for r in conn.execute("SELECT payload FROM analysis_history").fetchall()]
    conn.close()
    assert sorted(fresh) == [f"new-analysis_history-{i}" for i in range(3)]


def test_apply_aborts_delete_when_archive_fails(tmp_path, monkeypatch):
    db = tmp_path / "m.db"
    _make_db(db)
    before = _counts(db)

    def _boom(*args, **kwargs):
        raise RuntimeError("disk full simulated")

    monkeypatch.setattr(re_exec, "_archive_expired_rows", _boom)
    res = re_exec.execute_retention(
        db_path=db,
        apply=True,
        confirm=re_exec.APPLY_CONFIRM_TOKEN,
        archive_dir=tmp_path / "arch",
    )
    assert res["total_deleted"] == 0
    assert _counts(db) == before
    assert all(t["status"].startswith("aborted_archive_failed") for t in res["tables"])


def test_missing_table_degrades_gracefully(tmp_path):
    db = tmp_path / "partial.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE analysis_history (id INTEGER PRIMARY KEY, created_at TEXT, payload TEXT)")
    conn.execute("INSERT INTO analysis_history (created_at, payload) VALUES (datetime('now','localtime','-100 days'), 'x')")
    conn.commit()
    conn.close()
    res = re_exec.execute_retention(
        db_path=db,
        apply=True,
        confirm=re_exec.APPLY_CONFIRM_TOKEN,
        archive_dir=tmp_path / "arch",
    )
    assert res["total_deleted"] == 1
    assert _counts(db)["analysis_history"] == 0


def test_rotate_alerts_journal_default_disabled(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    journal = tmp_path / "data" / "trading_monitor_alerts.jsonl"
    journal.write_text("\n".join(f"line{i}" for i in range(50)) + "\n", encoding="utf-8")
    r0 = re_exec.rotate_alerts_journal(max_lines=0)
    assert r0["rotated_trigger"] is False
    assert journal.exists()
    r1 = re_exec.rotate_alerts_journal(max_lines=10, keep_files=2)
    assert r1["rotated_trigger"] is True
