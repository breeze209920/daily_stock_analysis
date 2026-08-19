# -*- coding: utf-8 -*-
"""Tests for the deployment fingerprint endpoint: GET /api/v1/system/version."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.app import create_app
from api.v1.endpoints import system_version

_REAL_DEPLOY_INFO = system_version._DEPLOY_INFO_PATH
_REAL_FRONTEND_INDEX = system_version._FRONTEND_INDEX_PATH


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
        with patch.object(system_version, "_DEPLOY_INFO_PATH", _REAL_DEPLOY_INFO):
            with patch.object(system_version, "_FRONTEND_INDEX_PATH", _REAL_FRONTEND_INDEX):
                resp = self.client.get("/api/v1/system/version")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        info = json.loads(_REAL_DEPLOY_INFO.read_text(encoding="utf-8"))
        self.assertEqual(body["version"], info["version"])
        self.assertEqual(body["git_sha"], info["git_sha"])
        self.assertEqual(body["build_time"], info["build_time"])
        self.assertEqual(body["backend_md5"], info["backend_md5"])
        self.assertIsNotNone(body["frontend_md5"])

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
