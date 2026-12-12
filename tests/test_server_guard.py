# -*- coding: utf-8 -*-
"""进程守护脚本的行为测试：崩溃循环触达重启上限后应主动退出。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / "scripts" / "run_server_guard.py"


class ServerGuardTest(unittest.TestCase):
    def test_crash_loop_hits_restart_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            entry = Path(tmp) / "crash_entry.py"
            entry.write_text("import sys\nsys.exit(3)\n", encoding="utf-8")

            env = os.environ.copy()
            env.update({
                "SERVER_GUARD_ENTRY": str(entry),
                "API_PORT": str(20000 + os.getpid() % 10000),
                "SERVER_GUARD_RESTART_DELAY": "0.5",
                "SERVER_GUARD_MAX_DELAY": "1",
                "SERVER_GUARD_MAX_RESTARTS": "2",
                "SERVER_GUARD_WINDOW_S": "60",
                "SERVER_GUARD_STARTUP_GRACE": "3600",
                "SERVER_GUARD_LOG_FILE": "",
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUTF8": "1",
            })

            result = subprocess.run(
                [sys.executable, str(GUARD)],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )

            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn("code=3", result.stdout)
            self.assertIn("超过上限", result.stdout)

    def test_missing_entry_returns_error(self):
        env = os.environ.copy()
        env["SERVER_GUARD_ENTRY"] = "scripts/__definitely_missing_entry__.py"
        env.update({
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
            "SERVER_GUARD_LOG_FILE": "",
        })
        result = subprocess.run(
            [sys.executable, str(GUARD)],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("未找到入口文件", result.stdout)


if __name__ == "__main__":
    unittest.main()
