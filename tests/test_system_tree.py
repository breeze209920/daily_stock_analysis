# -*- coding: utf-8 -*-
"""Tests for the server directory browsing endpoint: GET /api/v1/system/tree."""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

import src.auth as auth_mod
from api.app import create_app
from api.v1.endpoints import auth as auth_endpoint
from api.v1.endpoints import system_tree
from api.v1.endpoints.auth import LoginRequest


def _reset_auth_globals() -> None:
    auth_mod._auth_enabled = None
    auth_mod._session_secret = None
    auth_mod._password_hash_salt = None
    auth_mod._password_hash_stored = None
    auth_mod._rate_limit = {}


def _build_request(cookies=None):
    return SimpleNamespace(
        headers={},
        url=SimpleNamespace(scheme="http"),
        cookies=cookies or {},
        client=SimpleNamespace(host="127.0.0.1"),
    )


class SystemTreeEndpointTestCase(unittest.TestCase):
    """Tree endpoint should list the project dir, guard traversal and hide secrets."""

    @classmethod
    def setUpClass(cls):
        cls._root_tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._root_tmp.name)
        (tmp / "src").mkdir()
        (tmp / "src" / "service_a.py").write_text("print(1)", encoding="utf-8")
        (tmp / "main.py").write_text("print(2)", encoding="utf-8")
        (tmp / "credentials.pem").write_text("PRIVATE", encoding="utf-8")
        (tmp / ".env.prod").write_text("TOKEN=abc", encoding="utf-8")
        (tmp / "__pycache__").mkdir()
        (tmp / "__pycache__" / "cache.pyc").write_bytes(b"x")
        (tmp / "node_modules").mkdir()

        # 启用鉴权：数据目录独立临时目录，避免污染真实密码文件
        cls._data_tmp = tempfile.TemporaryDirectory()
        cls._original_env_file = os.environ.get("ENV_FILE")
        env_path = Path(cls._data_tmp.name) / ".env"
        env_path.write_text("ADMIN_AUTH_ENABLED=true\n", encoding="utf-8")
        os.environ["ENV_FILE"] = str(env_path)

        _reset_auth_globals()
        cls._auth_patcher = patch.object(auth_mod, "_is_auth_enabled_from_env", return_value=True)
        cls._data_dir_patcher = patch.object(auth_mod, "_get_data_dir", return_value=Path(cls._data_tmp.name))
        cls._root_patcher = patch.object(system_tree, "PROJECT_ROOT", tmp)
        cls._auth_patcher.start()
        cls._data_dir_patcher.start()
        cls._root_patcher.start()

        cls.client = TestClient(create_app(static_dir=tmp / "static"))
        # 首次登录设置初始密码并携带会话 cookie
        resp = asyncio.run(auth_endpoint.auth_login(
            _build_request(),
            LoginRequest(password="testpass123", passwordConfirm="testpass123"),
        ))
        cookie_header = resp.headers.get("set-cookie", "")
        cls._session = cookie_header.split(";")[0].split("=", 1)[1] if "dsa_session=" in cookie_header else ""
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        cls._auth_patcher.stop()
        cls._data_dir_patcher.stop()
        cls._root_patcher.stop()
        _reset_auth_globals()
        if cls._original_env_file is None:
            os.environ.pop("ENV_FILE", None)
        else:
            os.environ["ENV_FILE"] = cls._original_env_file
        cls._root_tmp.cleanup()
        cls._data_tmp.cleanup()
        super().tearDownClass()

    def _get(self, url: str, **params):
        headers = {"Cookie": f"dsa_session={self._session}"} if self._session else {}
        return self.client.get(url, params=params, headers=headers)

    def test_lists_dir_and_skips_sensitive_entries(self):
        resp = self._get("/api/v1/system/tree")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        names = [e["name"] for e in body["entries"]]
        self.assertIn("main.py", names)
        self.assertIn("src", names)
        self.assertNotIn("credentials.pem", names)
        self.assertNotIn(".env.prod", names)
        self.assertNotIn("__pycache__", names)
        self.assertNotIn("node_modules", names)
        src = next(e for e in body["entries"] if e["name"] == "src")
        self.assertEqual(src["type"], "dir")

    def test_path_query_and_md5(self):
        resp = self._get("/api/v1/system/tree", path="src", hash=True)
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["path"], "src")
        entry = body["entries"][0]
        self.assertEqual(entry["name"], "service_a.py")
        self.assertEqual(entry["type"], "file")
        self.assertEqual(len(entry["md5"] or ""), 32)

    def test_rejects_path_traversal(self):
        resp = self._get("/api/v1/system/tree", path="..")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"], "invalid_path")

    def test_requires_auth(self):
        resp = self.client.get("/api/v1/system/tree")
        self.assertEqual(resp.status_code, 401)


if __name__ == "__main__":
    unittest.main()
