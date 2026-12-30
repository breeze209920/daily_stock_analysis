# -*- coding: utf-8 -*-
"""交易决策辅助端点契约测试（P08）。

用 TestClient + mock 日线取数，验证 /api/v1/jiayi-score/decision-assist：
- 路由可达、参数校验（mode/horizon/latest_price）符合声明；
- 成功回执与数据不足回执都带完整字段（对齐前端 DecisionAssist 契约）；
- 缓存命中标记cached；refresh 绕过缓存。
不触发任何真实网络 / 模型推理。
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from fastapi.testclient import TestClient

from tests.litellm_stub import ensure_litellm_stub

ensure_litellm_stub()

from api.app import create_app  # noqa: E402
from api.v1.endpoints import jiayi_score as ja  # noqa: E402


def _frame(n: int = 30) -> pd.DataFrame:
    rows = []
    for i in range(n):
        c = 10.0 + i * 0.05
        rows.append({
            "date": f"2026-11-{i + 1:02d}",
            "open": c - 0.02, "high": c + 0.08, "low": c - 0.10,
            "close": c, "volume": 100000 + i,
        })
    return pd.DataFrame(rows)


def _df_to_rows(frame):
    if frame is None or frame.empty:
        return []
    return frame.to_dict("records")


class DecisionAssistApiTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._temp_dir = tempfile.TemporaryDirectory()
        cls.client = TestClient(create_app(static_dir=Path(cls._temp_dir.name)))

    @classmethod
    def tearDownClass(cls):
        cls._temp_dir.cleanup()

    def setUp(self):
        ja._DECISION_ASSIST_CACHE._items.clear()

    def _get(self, **params):
        # 把「最新已完成交易日」对齐到夹具末根 2026-11-30，避免真实时钟触发断档守卫
        with patch("api.v1.endpoints.kline._fetch_daily_bars", return_value=(_frame(), "unit-test")), \
             patch("api.v1.endpoints.dashboard._df_to_rows", side_effect=_df_to_rows), \
             patch("src.core.trading_calendar.get_effective_trading_date",
                   return_value=date(2026, 11, 30)):
            return self.client.get("/api/v1/jiayi-score/decision-assist", params=params)

    def test_missing_latest_session_degrades_to_insufficient(self):
        """日线末根滞后于最新已完成交易日 → 不给方向结论，显式列出缺失交易日。"""
        with patch("api.v1.endpoints.kline._fetch_daily_bars", return_value=(_frame(), "unit-test")), \
             patch("api.v1.endpoints.dashboard._df_to_rows", side_effect=_df_to_rows), \
             patch("src.core.trading_calendar.get_effective_trading_date",
                   return_value=date(2026, 12, 2)):
            resp = self.client.get("/api/v1/jiayi-score/decision-assist", params={"code": "600519"})
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()["data"]
        self.assertFalse(data["available"])
        self.assertFalse(data["actionable"])
        self.assertEqual(data["feasibility"], "insufficient")
        self.assertTrue(data["data_gaps"]["missing_latest"])
        self.assertIn("2026-12-01", data["data_gaps"]["missing_latest"])

    def test_success_payload_full_shape(self):
        resp = self._get(code="600519", mode="short")
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertTrue(body["success"])
        self.assertFalse(body["cached"])
        data = body["data"]
        self.assertTrue(data["available"])
        self.assertEqual(data["source"], "unit-test")
        for key in ("target", "t1", "confidence", "reasons", "disclaimer", "feasibility"):
            self.assertIn(key, data)
        self.assertIn("date_hint", data["target"])

    def test_unavailable_payload_full_shape(self):
        with patch("api.v1.endpoints.kline._fetch_daily_bars", return_value=(None, "unit-test")), \
             patch("api.v1.endpoints.dashboard._df_to_rows", side_effect=_df_to_rows):
            resp = self.client.get("/api/v1/jiayi-score/decision-assist", params={"code": "600519"})
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()["data"]
        self.assertFalse(data["available"])
        for key in ("target", "t1", "holding", "confidence", "feasibility", "reason"):
            self.assertIn(key, data)
        self.assertEqual(data["feasibility"], "insufficient")

    def test_cache_hit_marked(self):
        first = self._get(code="600519")
        second = self._get(code="600519")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertFalse(first.json()["cached"])
        self.assertTrue(second.json()["cached"])

    def test_refresh_bypasses_cache(self):
        self._get(code="600519")
        refreshed = self._get(code="600519", refresh=True)
        self.assertFalse(refreshed.json()["cached"])

    def test_parameter_validation(self):
        bad_mode = self._get(code="600519", mode="bogus")
        self.assertEqual(bad_mode.status_code, 422)
        bad_horizon = self._get(code="600519", mode="long", horizon=99)
        self.assertEqual(bad_horizon.status_code, 422)
        bad_price = self._get(code="600519", latest_price=0)
        self.assertEqual(bad_price.status_code, 422)
        empty_code = self._get(code="   ")
        self.assertEqual(empty_code.status_code, 400)


if __name__ == "__main__":
    unittest.main()
