# -*- coding: utf-8 -*-
"""Regression tests for TushareFetcher HTTP client initialization."""

import importlib.util
import json
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from tests.litellm_stub import ensure_litellm_stub

ensure_litellm_stub()

try:
    json_repair_available = importlib.util.find_spec("json_repair") is not None
except ValueError:
    json_repair_available = "json_repair" in sys.modules

if not json_repair_available and "json_repair" not in sys.modules:
    sys.modules["json_repair"] = MagicMock()

from data_provider.base import (
    DataFetchError,
    DataSourceUnavailableError,
    RateLimitError,
)
from data_provider.tushare_fetcher import TushareFetcher, _TushareHttpClient


class TestTushareHttpClient(unittest.TestCase):
    """Ensure the lightweight HTTP client preserves Tushare Pro request semantics."""

    def test_query_http_error_maps_to_structured_exceptions(self) -> None:
        """审计 M18：裸 Exception → 结构化异常（429→RateLimit，其他→Unavailable）。"""
        client = _TushareHttpClient(token="demo-token", timeout=15)

        with patch(
            "data_provider.tushare_fetcher.requests.post",
            return_value=MagicMock(status_code=429, text=""),
        ):
            with self.assertRaises(RateLimitError) as ctx:
                client.daily(ts_code="600519.SH")
        self.assertIn("HTTP 429", str(ctx.exception))

        with patch(
            "data_provider.tushare_fetcher.requests.post",
            return_value=MagicMock(status_code=503, text=""),
        ):
            with self.assertRaises(DataSourceUnavailableError):
                client.daily(ts_code="600519.SH")

    def test_query_business_error_is_data_fetch_error(self) -> None:
        """业务级错误（code!=0）不进入熔断/重试判定，但归入主异常体系。"""
        client = _TushareHttpClient(token="bad-token", timeout=15)
        response = MagicMock(
            status_code=200,
            text=json.dumps({"code": 40101, "msg": "token无效"}),
        )

        with patch("data_provider.tushare_fetcher.requests.post", return_value=response):
            with self.assertRaises(DataFetchError) as ctx:
                client.daily(ts_code="600519.SH")
        self.assertEqual(str(ctx.exception), "token无效")
        # 明确排除子类：业务错误不是限流也不是源不可用
        self.assertNotIsInstance(ctx.exception, RateLimitError)
        self.assertNotIsInstance(ctx.exception, DataSourceUnavailableError)

    def test_query_posts_to_official_pro_endpoint(self) -> None:
        client = _TushareHttpClient(token="demo-token", timeout=15)
        response = MagicMock(
            status_code=200,
            text=json.dumps(
                {
                    "code": 0,
                    "data": {
                        "fields": ["ts_code", "close"],
                        "items": [["600519.SH", 1688.0]],
                    },
                }
            ),
        )

        with patch("data_provider.tushare_fetcher.requests.post", return_value=response) as post_mock:
            df = client.daily(ts_code="600519.SH", start_date="20260320", end_date="20260325")

        post_mock.assert_called_once_with(
            "http://api.tushare.pro",
            json={
                "api_name": "daily",
                "token": "demo-token",
                "params": {
                    "ts_code": "600519.SH",
                    "start_date": "20260320",
                    "end_date": "20260325",
                },
                "fields": "",
            },
            timeout=15,
        )
        self.assertEqual(df.to_dict(orient="records"), [{"ts_code": "600519.SH", "close": 1688.0}])


class TestTushareFetcherInit(unittest.TestCase):
    """Ensure fetcher initialization no longer depends on the tushare SDK package."""

    def test_init_builds_http_client_when_token_present(self) -> None:
        config = SimpleNamespace(tushare_token="demo-token")

        with patch("data_provider.tushare_fetcher.get_config", return_value=config):
            fetcher = TushareFetcher()

        self.assertIsInstance(fetcher._api, _TushareHttpClient)
        self.assertTrue(fetcher.is_available())
        self.assertEqual(fetcher.priority, -1)


if __name__ == "__main__":
    unittest.main()
