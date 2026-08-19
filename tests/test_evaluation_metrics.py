# -*- coding: utf-8 -*-
"""P0 精准率验证机制测试：评估指标端点 + 基线对比纯函数。"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

import src.auth as auth
from api.app import create_app
from api.v1.endpoints.evaluation_metrics import build_metrics_payload
from scripts.eval_baseline import (
    build_empty_baseline,
    compare_metrics,
    extract_cumulative_metrics,
)
from src.config import Config
from src.services.prediction_verification_service import PredictionVerificationService
from src.storage import DatabaseManager


def _reset_auth_globals() -> None:
    auth._auth_enabled = None
    auth._session_secret = None
    auth._password_hash_salt = None
    auth._password_hash_stored = None
    auth._rate_limit = {}


class EvaluationMetricsEndpointTestCase(unittest.TestCase):
    """GET /api/v1/evaluation/metrics 只读契约。"""

    def setUp(self) -> None:
        _reset_auth_globals()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp_dir.name)
        env_path = self.data_dir / ".env"
        env_path.write_text(
            "\n".join([
                "STOCK_LIST=600519",
                "ADMIN_AUTH_ENABLED=false",
                f"DATABASE_PATH={self.data_dir / 'eval_api_test.db'}",
            ]) + "\n",
            encoding="utf-8",
        )
        os.environ["ENV_FILE"] = str(env_path)
        os.environ["DATABASE_PATH"] = str(self.data_dir / 'eval_api_test.db')
        Config.reset_instance()
        DatabaseManager.reset_instance()
        self.client = TestClient(create_app(static_dir=self.data_dir / "empty-static"))

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        os.environ.pop("ENV_FILE", None)
        os.environ.pop("DATABASE_PATH", None)
        self.temp_dir.cleanup()
        _reset_auth_globals()

    def test_metrics_endpoint_returns_schema(self):
        resp = self.client.get("/api/v1/evaluation/metrics")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["schema_version"], 1)
        self.assertEqual(body["source"], "prediction_verification")
        self.assertIn("generated_at", body)
        summary = body["summary"]
        for key in ("verified", "pending", "weekly", "cumulative", "until"):
            self.assertIn(key, summary)
        cumulative = summary["cumulative"]
        for horizon in ("short_term", "medium_term"):
            self.assertIn(horizon, cumulative)
            self.assertIn("hit_rate", cumulative[horizon])
            self.assertIn("by_direction", cumulative)

    def test_build_metrics_payload_uses_service(self):
        payload = build_metrics_payload(PredictionVerificationService(), weeks=2)
        self.assertEqual(payload["window_weeks"], 2)
        self.assertIn("summary", payload)


class CompareMetricsTestCase(unittest.TestCase):
    """基线劣化对比纯函数。"""

    @staticmethod
    def _payload(short_hit_rate, short_directional, short_reverse=None, medium_hit_rate=None, medium_directional=0):
        summary = {
            "summary": {
                "verified": short_directional + medium_directional,
                "pending": 0,
                "cumulative": {
                    "short_term": {
                        "samples": short_directional,
                        "directional": short_directional,
                        "hit_rate": short_hit_rate,
                        "reverse_deviation_rate": short_reverse,
                        "avg_return": 0.01,
                    },
                    "medium_term": {
                        "samples": medium_directional,
                        "directional": medium_directional,
                        "hit_rate": medium_hit_rate,
                        "reverse_deviation_rate": None,
                        "avg_return": None,
                    },
                    "by_direction": {"short_term": {}, "medium_term": {}},
                },
            }
        }
        return summary

    def test_detects_hit_rate_drop_beyond_threshold(self):
        base = self._payload(short_hit_rate=60.0, short_directional=30)
        cur = self._payload(short_hit_rate=56.0, short_directional=30)
        violations = compare_metrics(cur, base)
        self.assertTrue(any("short_term.hit_rate" in v for v in violations))

    def test_ignores_small_drop(self):
        base = self._payload(short_hit_rate=60.0, short_directional=30)
        cur = self._payload(short_hit_rate=58.0, short_directional=30)
        self.assertEqual(compare_metrics(cur, base), [])

    def test_ignores_low_sample_metrics(self):
        base = self._payload(short_hit_rate=60.0, short_directional=5)
        cur = self._payload(short_hit_rate=40.0, short_directional=5)
        self.assertEqual(compare_metrics(cur, base), [])

    def test_detects_reverse_deviation_rate_rise_beyond_threshold(self):
        base = self._payload(short_hit_rate=60.0, short_directional=30, short_reverse=10.0)
        cur = self._payload(short_hit_rate=60.0, short_directional=30, short_reverse=13.0)
        violations = compare_metrics(cur, base)
        self.assertTrue(any("reverse_deviation_rate" in v for v in violations))

    def test_ignores_small_reverse_deviation_rate_rise(self):
        base = self._payload(short_hit_rate=60.0, short_directional=30, short_reverse=10.0)
        cur = self._payload(short_hit_rate=60.0, short_directional=30, short_reverse=11.0)
        self.assertEqual(compare_metrics(cur, base), [])

    def test_none_current_reverse_means_violation_when_baseline_sampled(self):
        base = self._payload(short_hit_rate=60.0, short_directional=30, short_reverse=10.0)
        cur = self._payload(short_hit_rate=60.0, short_directional=0, short_reverse=None)
        violations = compare_metrics(cur, base)
        self.assertTrue(any("reverse_deviation_rate" in v for v in violations))

    def test_extract_cumulative_metrics_flattens_reverse_rate(self):
        flat = extract_cumulative_metrics(
            self._payload(short_hit_rate=55.0, short_directional=10, short_reverse=12.5)
        )
        self.assertEqual(flat["summary.cumulative.short_term.reverse_deviation_rate"], 12.5)

    def test_none_current_means_violation_when_baseline_sampled(self):
        base = self._payload(short_hit_rate=60.0, short_directional=30)
        cur = self._payload(short_hit_rate=None, short_directional=0)
        violations = compare_metrics(cur, base)
        self.assertTrue(any("当前无验证样本" in v for v in violations))

    def test_extract_cumulative_metrics_flattens(self):
        flat = extract_cumulative_metrics(self._payload(short_hit_rate=55.0, short_directional=10))
        self.assertEqual(flat["summary.cumulative.short_term.hit_rate"], 55.0)
        self.assertEqual(flat["summary.cumulative.short_term.directional"], 10)


class BaselineSchemaTestCase(unittest.TestCase):
    def test_empty_baseline_schema(self):
        payload = build_empty_baseline()
        self.assertEqual(payload["schema_version"], 1)
        self.assertIn("generated_at", payload)
        flat = extract_cumulative_metrics(payload)
        self.assertIn("summary.cumulative.short_term.hit_rate", flat)


if __name__ == "__main__":
    unittest.main()
