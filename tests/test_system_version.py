# -*- coding: utf-8 -*-
"""Tests for the deployment fingerprint endpoint: GET /api/v1/system/version."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.app import create_app
from api.v1.endpoints import system_version


def _make_client():
    temp_dir = tempfile.TemporaryDirectory()
    return temp_dir, TestClient(create_app(static_dir=Path(temp_dir.name)))


class SystemVersionEndpointTestCase(unittest.TestCase):
    """Version endpoint should be public and reflect deploy_info.json."""

    @classmethod
    def setUpClass(cls):
        cls._temp_dir, cls.client = _make_client()

    @classmethod
    def tearDownClass(cls):
        cls._temp_dir.cleanup()

    def test_version_endpoint_is_public_and_200(self):
        resp = self.client.get("/api/v1/system/version")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        for field in ("version", "git_sha", "build_time", "frontend_md5", "backend_md5"):
            self.assertIn(field, body)

    def test_returns_deploy_info_values_when_present(self):
        # deploy_info.json 是打包产物，clean checkout 下不存在；这里用临时目录构造，
        # 避免测试依赖本机是否执行过部署脚本。
        info = {
            "version": "9.9.9",
            "git_sha": "abc1234",
            "build_time": "2026-01-02T03:04:05+08:00",
            "backend_md5": "deadbeef",
        }
        index_html = b"<html><body>test</body></html>"
        with tempfile.TemporaryDirectory() as tmp:
            deploy_info_path = Path(tmp) / "deploy_info.json"
            index_path = Path(tmp) / "index.html"
            deploy_info_path.write_text(json.dumps(info), encoding="utf-8")
            index_path.write_bytes(index_html)
            with patch.object(system_version, "_DEPLOY_INFO_PATH", deploy_info_path):
                with patch.object(system_version, "_FRONTEND_INDEX_PATH", index_path):
                    resp = self.client.get("/api/v1/system/version")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["version"], info["version"])
        self.assertEqual(body["git_sha"], info["git_sha"])
        self.assertEqual(body["build_time"], info["build_time"])
        self.assertEqual(body["backend_md5"], info["backend_md5"])
        self.assertEqual(body["frontend_md5"], hashlib.md5(index_html).hexdigest())

    def test_graceful_fallback_when_deploy_info_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "deploy_info.json"
            with patch.object(system_version, "_DEPLOY_INFO_PATH", missing):
                with patch.object(system_version, "_FRONTEND_INDEX_PATH", Path(tmp) / "index.html"):
                    resp = self.client.get("/api/v1/system/version")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["git_sha"], "unknown")
        self.assertEqual(body["backend_md5"], "unknown")
        self.assertIsNone(body["build_time"])
        self.assertIsNone(body["frontend_md5"])


if __name__ == "__main__":
    unittest.main()
