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
    assert len(report["top_files"]) <= 3
    assert report["note"].startswith("只读审计")
    after = {p.name: p.stat().st_size for p in (ROOT / "data").glob("*.db")}
    assert before == after
