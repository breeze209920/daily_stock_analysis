# -*- coding: utf-8 -*-
"""新股识别与提醒 API 集成测试（6 个端点的 200/400/404 与响应结构）。"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

try:
    import litellm  # noqa: F401
except ModuleNotFoundError:
    sys.modules["litellm"] = MagicMock()

from fastapi.testclient import TestClient

from api.app import create_app
from api.v1.endpoints import new_stocks as new_stocks_api
from src.config import Config
from src.repositories.new_stock_repo import NewStockRepository
from src.services import new_stock_service as svc
from src.storage import DatabaseManager


class NewStockApiTestCase(unittest.TestCase):
    """New Stock API 契约测试。"""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        data_dir = Path(self.temp_dir.name)
        db_path = data_dir / "new_stock_api.db"
        env_path = data_dir / ".env"
        env_path.write_text(
            "\n".join(
                [
                    "STOCK_LIST=600519",
                    "ADMIN_AUTH_ENABLED=false",
                    "STOCK_PLATFORM_ENABLED=false",
                    f"DATABASE_PATH={db_path}",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        os.environ["ENV_FILE"] = str(env_path)
        os.environ["DATABASE_PATH"] = str(db_path)
        os.environ["STOCK_PLATFORM_ENABLED"] = "false"
        Config.reset_instance()
        DatabaseManager.reset_instance()
        app = create_app(static_dir=data_dir / "empty-static")
        self.client = TestClient(app)
        self.db = DatabaseManager.get_instance()
        self.repo = NewStockRepository(db_manager=self.db)

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        os.environ.pop("ENV_FILE", None)
        os.environ.pop("DATABASE_PATH", None)
        os.environ.pop("STOCK_PLATFORM_ENABLED", None)
        self.temp_dir.cleanup()

    def _seed(self, code: str = "600001", **overrides) -> None:
        fields = {
            "name": "测试新股",
            "listing_date": date(2026, 1, 5),
            "first_trading_date": date(2026, 1, 5),
            "regular_start_date": date(2026, 1, 12),
            "window_trading_days": 5,
            "verified": True,
            "verified_by": "exchange",
            "conflict": False,
            "review_status": "none",
            "last_computed_at": datetime.now(),
        }
        fields.update(overrides)
        self.repo.upsert_registry(code, fields)

    def test_list_and_detail_contract(self) -> None:
        self._seed()
        with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 5)):
            resp = self.client.get("/api/v1/new-stocks/list")
        self.assertEqual(resp.status_code, 200, resp.text)
        payload = resp.json()
        self.assertTrue(payload["success"])
        self.assertEqual(payload["data"]["windowTradingDays"], 5)
        self.assertIsNotNone(payload["data"]["updatedAt"])
        item = payload["data"]["items"][0]
        self.assertEqual(item["code"], "600001")
        self.assertEqual(item["state"], "in_window")
        self.assertEqual(item["verifiedBy"], "exchange")
        for key in (
            "listingDate",
            "firstTradingDate",
            "regularStartDate",
            "tradingDaysElapsed",
            "remainingWindowDays",
            "stateLabel",
            "board",
            "boardLabel",
            "noLimitTradingDays",
            "afterLimitPct",
            "verified",
            "verifiedBy",
            "conflict",
            "reviewStatus",
            "sources",
            "evidence",
        ):
            self.assertIn(key, item)
        # 600001 属主板：无「无涨跌幅期」，首日放宽，次日即转常规
        self.assertEqual(item["board"], "main")
        self.assertEqual(item["boardLabel"], "主板")
        self.assertEqual(item["noLimitTradingDays"], 0)
        self.assertEqual(item["afterLimitPct"], 10)

        detail = self.client.get("/api/v1/new-stocks/600001")
        self.assertEqual(detail.status_code, 200, detail.text)
        detail_data = detail.json()["data"]
        self.assertEqual(detail_data["code"], "600001")
        self.assertEqual(detail_data["board"], "main")
        self.assertEqual(detail_data["boardLabel"], "主板")
        self.assertEqual(detail_data["noLimitTradingDays"], 0)
        self.assertEqual(detail_data["afterLimitPct"], 10)

    def test_list_board_fields_for_gem(self) -> None:
        self._seed("301686")
        with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 7)):
            resp = self.client.get("/api/v1/new-stocks/list")
        self.assertEqual(resp.status_code, 200, resp.text)
        item = resp.json()["data"]["items"][0]
        self.assertEqual(item["board"], "gem")
        self.assertEqual(item["boardLabel"], "创业板")
        self.assertEqual(item["noLimitTradingDays"], 5)
        self.assertEqual(item["afterLimitPct"], 20)
        self.assertEqual(item["state"], "in_window")
        self.assertIn("3/5", item["stateLabel"])
        self.assertEqual(item["remainingWindowDays"], 2)

    def test_detail_not_found(self) -> None:
        resp = self.client.get("/api/v1/new-stocks/999999")
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.json()["error"], "not_found")

    def test_list_invalid_status_returns_400(self) -> None:
        resp = self.client.get("/api/v1/new-stocks/list", params={"status": "bogus"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"], "validation_error")

    def test_refresh_contract(self) -> None:
        candidates = [{"code": "600001", "first_bar": date(2026, 1, 5), "bars": 6}]
        # 数据源改为注入式假实现，避免测试走到真实 akshare / 仓库 / baostock
        service = svc.NewStockService(
            repo=self.repo,
            exchange_loader=lambda days: ([], {}),
            warehouse_loader=lambda days: (candidates, True),
            baostock_loader=lambda code: {"ok": True, "ipo_date": date(2026, 1, 5), "name": "测试新股"},
            index_lookup=lambda code: {"ok": True, "exists": True, "name": "测试新股"},
        )
        with patch.object(new_stocks_api, "NewStockService", return_value=service), \
             patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 7)):
            resp = self.client.post("/api/v1/new-stocks/refresh", json={})
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()["data"]
        self.assertEqual(data["scanned"], 1)
        self.assertEqual(data["upserted"], 1)
        self.assertEqual(data["verified"], 1)
        self.assertEqual(data["conflicts"], 0)
        self.assertEqual(data["tradingDate"], "2026-01-07")
        self.assertIn("durationMs", data)
        # 仓库 + baostock 双源一致 → verifiedBy=multi_source
        self.assertEqual(self.repo.get_by_code("600001").verified_by, "multi_source")

    def test_refresh_invalid_lookback_returns_400(self) -> None:
        resp = self.client.post("/api/v1/new-stocks/refresh", json={"lookbackDays": 0})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"], "validation_error")

    def test_today_alerts_contract(self) -> None:
        self._seed("301686")  # 创业板：5 日无涨跌幅期
        with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 9)):
            resp = self.client.get("/api/v1/new-stocks/alerts/today")
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()["data"]
        self.assertEqual(data["tradingDate"], "2026-01-09")
        self.assertEqual(len(data["notices"]), 1)
        notice = data["notices"][0]
        self.assertEqual(notice["noticeType"], "window_last_day")
        self.assertEqual(notice["key"], "301686:window_last_day:2026-01-09")
        self.assertEqual(notice["severity"], "warning")
        self.assertEqual(notice["name"], "测试新股")

    def test_stats_contract(self) -> None:
        self._seed()
        resp = self.client.get("/api/v1/new-stocks/stats")
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()["data"]
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["verified"], 1)
        self.assertEqual(data["accuracyPct"], 100.0)
        self.assertEqual(data["windowDays"], 5)
        self.assertTrue(data["suggestions"])

    def test_review_contract(self) -> None:
        self._seed()
        ok = self.client.post(
            "/api/v1/new-stocks/600001/review",
            json={"decision": "confirm", "note": "确认"},
        )
        self.assertEqual(ok.status_code, 200, ok.text)
        ok_data = ok.json()["data"]
        self.assertEqual(ok_data["reviewStatus"], "confirmed")
        # 复核返回同样走板块感知序列化路径
        self.assertEqual(ok_data["board"], "main")
        self.assertEqual(ok_data["boardLabel"], "主板")
        self.assertEqual(ok_data["noLimitTradingDays"], 0)
        self.assertEqual(ok_data["afterLimitPct"], 10)

        bad_decision = self.client.post(
            "/api/v1/new-stocks/600001/review", json={"decision": "bogus"}
        )
        self.assertEqual(bad_decision.status_code, 400)
        self.assertEqual(bad_decision.json()["error"], "validation_error")

        bad_date = self.client.post(
            "/api/v1/new-stocks/600001/review",
            json={"decision": "correct", "listingDate": "2026/01/05"},
        )
        self.assertEqual(bad_date.status_code, 400)

        missing = self.client.post(
            "/api/v1/new-stocks/999999/review", json={"decision": "confirm"}
        )
        self.assertEqual(missing.status_code, 404)


if __name__ == "__main__":
    unittest.main()
