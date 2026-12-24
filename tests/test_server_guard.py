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

    def test_log_rotation_caps_file_size(self):
        """日志超过阈值后复制备份并原地截断，历史备份按数量滚动。"""
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "guard.log"
            probe = Path(tmp) / "probe.py"
            probe.write_text(
                "import importlib.util, pathlib, sys\n"
                "guard_path, log_path = sys.argv[1], pathlib.Path(sys.argv[2])\n"
                "spec = importlib.util.spec_from_file_location('guard_mod', guard_path)\n"
                "mod = importlib.util.module_from_spec(spec)\n"
                "spec.loader.exec_module(mod)\n"
                "log_path.write_bytes(b'x' * 4096)\n"
                "assert mod._rotate_log(force=True) is True\n"
                "assert log_path.stat().st_size == 0\n"
                "assert pathlib.Path(str(log_path) + '.1').stat().st_size == 4096\n"
                "log_path.write_bytes(b'y' * 4096)\n"
                "assert mod._rotate_log(force=True) is True\n"
                "assert pathlib.Path(str(log_path) + '.2').stat().st_size == 4096\n"
                "assert pathlib.Path(str(log_path) + '.1').read_bytes()[:1] == b'y'\n"
                "print('rotation-ok')\n",
                encoding="utf-8",
            )
            env = os.environ.copy()
            env.update({
                "SERVER_GUARD_LOG_FILE": str(log_path),
                "SERVER_GUARD_LOG_MAX_BYTES": "1024",
                "SERVER_GUARD_LOG_BACKUPS": "2",
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUTF8": "1",
            })
            result = subprocess.run(
                [sys.executable, str(probe), str(GUARD), str(log_path)],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("rotation-ok", result.stdout)


if __name__ == "__main__":
    unittest.main()
