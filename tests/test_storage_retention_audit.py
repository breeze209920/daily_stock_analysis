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
