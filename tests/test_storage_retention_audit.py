# -*- coding: utf-8 -*-
"""存储容量审计脚本的只读性验证（P1-6）。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "storage_retention_audit.py"


def test_storage_audit_outputs_json_without_modifying_files():
    before = {p.name: p.stat().st_size for p in (ROOT / "data").glob("*.db")}
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--json", "--top", "3"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    import json

    report = json.loads(proc.stdout)
    assert "top_files" in report and "retention_envs" in report
    assert "schema_migrations" in report
    assert "retention_plan" in report and report["retention_plan"]["dry_run"] is True
    assert len(report["top_files"]) <= 3
    assert report["note"].startswith("只读审计")
    after = {p.name: p.stat().st_size for p in (ROOT / "data").glob("*.db")}
    assert before == after


def test_schema_migration_status_reads_versions_readonly(monkeypatch, tmp_path):
    """构造含 schema_migrations 的最小 SQLite 库，验证只读读取版本台账。"""
    import sqlite3
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    import storage_retention_audit as audit

    db = tmp_path / "mini.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE schema_migrations (version TEXT PRIMARY KEY, description TEXT, applied_at TEXT)"
    )
    conn.execute(
        "INSERT INTO schema_migrations VALUES ('2026-01-01-baseline', 'init', '2026-01-01 00:00:00')"
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("DATABASE_PATH", str(db))
    status = audit._schema_migration_status()
    assert status["available"] is True
    assert status["count"] == 1
    assert status["versions"][0]["version"] == "2026-01-01-baseline"


def test_schema_migration_status_degrades_when_db_missing(monkeypatch, tmp_path):
    """主库不存在时优雅降级，不抛异常、不创建文件。"""
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    import storage_retention_audit as audit

    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "nonexistent.db"))
    status = audit._schema_migration_status()
    assert status["available"] is False
    assert status["reason"] == "db_not_found"
    assert not (tmp_path / "nonexistent.db").exists()


def test_retention_dry_run_plan_counts_expired_rows_readonly(monkeypatch, tmp_path):
    """构造含过期/未过期行的主库，验证 dry-run 预估准确且绝不删除数据。"""
    import sqlite3
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    import storage_retention_audit as audit

    db = tmp_path / "mini.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE analysis_history (id INTEGER, created_at TEXT)")
    conn.execute("CREATE TABLE intelligence_items (id INTEGER, fetched_at TEXT)")
    conn.execute("CREATE TABLE llm_usage (id INTEGER, called_at TEXT)")
    # 过期行（100 天前）与未过期行（今天）
    conn.execute("INSERT INTO analysis_history VALUES (1, datetime('now','localtime','-100 days'))")
    conn.execute("INSERT INTO analysis_history VALUES (2, datetime('now','localtime'))")
    conn.execute("INSERT INTO intelligence_items VALUES (1, datetime('now','localtime','-200 days'))")
    conn.execute("INSERT INTO llm_usage VALUES (1, datetime('now','localtime'))")
    conn.commit()
    conn.close()

    monkeypatch.setenv("DATABASE_PATH", str(db))
    plan = audit._retention_dry_run_plan()
    assert plan["dry_run"] is True
    assert plan["retention_days"] == 90
    assert plan["status"] == "ok"
    assert plan["total_expired_rows"] == 2
    by_table = {t["table"]: t["expired_rows"] for t in plan["tables"]}
    assert by_table == {"analysis_history": 1, "intelligence_items": 1, "llm_usage": 0}

    # 只读校验：行数未变
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT COUNT(*) FROM analysis_history").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM intelligence_items").fetchone()[0] == 1
    conn.close()


def test_retention_dry_run_plan_degrades_when_table_missing(monkeypatch, tmp_path):
    """缺表时逐表降级为 skipped，不影响其他表统计。"""
    import sqlite3
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    import storage_retention_audit as audit

    db = tmp_path / "partial.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE analysis_history (id INTEGER, created_at TEXT)")
    conn.execute("INSERT INTO analysis_history VALUES (1, datetime('now','localtime','-100 days'))")
    conn.commit()
    conn.close()

    monkeypatch.setenv("DATABASE_PATH", str(db))
    plan = audit._retention_dry_run_plan()
    assert plan["status"] == "ok"
    assert plan["total_expired_rows"] == 1
    by_table = {t["table"]: t for t in plan["tables"]}
    assert by_table["analysis_history"]["status"] == "ok"
    assert by_table["intelligence_items"]["status"].startswith("skipped:")
    assert by_table["intelligence_items"]["expired_rows"] is None


def test_retention_envs_cover_key_ledgers():
    """关键台账的保留开关已在审计清单中，避免治理盲区。"""
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    import storage_retention_audit as audit

    names = {name for name, _, _ in audit.RETENTION_ENVS}
    assert {
        "KRONOS_NEXT_DAY_LEDGER_DAYS",
        "LIMIT_UP_PROB_LEDGER_DAYS",
        "KRONOS_NEXT_DAY_FUSION_LEDGER_DAYS",
        "DSA_DISABLE_STARTUP_CLEANUP",
    } <= names
