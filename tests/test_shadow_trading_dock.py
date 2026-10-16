import os
import unittest

from fastapi.testclient import TestClient

from api.app import create_app
from src.config import Config
from src.storage import DatabaseManager


class ShadowTradingDockTestCase(unittest.TestCase):
    def setUp(self):
        os.environ["ADMIN_AUTH_ENABLED"] = "false"
        Config.reset_instance()
        DatabaseManager.reset_instance()
        app = create_app()
        self.client = TestClient(app)

    def test_get_dock_predictions(self):
        resp = self.client.get("/api/v1/shadow-trading/dock/predictions")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("items", data)
        self.assertIsInstance(data["items"], list)
        if len(data["items"]) > 0:
            item = data["items"][0]
            self.assertIn("code", item)
            self.assertIn("win_probability", item)
            self.assertIn("entry_signal", item)

    def test_get_dock_settlements(self):
        resp = self.client.get("/api/v1/shadow-trading/dock/settlements")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("summary", data)
        self.assertIn("trades", data)
        summary = data["summary"]
        self.assertIn("total_pnl", summary)
        self.assertIn("win_rate", summary)
        self.assertIn("win_loss_ratio", summary)

    def test_trigger_dock_settle(self):
        resp = self.client.post("/api/v1/shadow-trading/dock/settle")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("summary", data)

    def test_get_dock_predictions_with_locked_stock(self):
        # 锁定一只股票记录入库
        lock_resp = self.client.post("/api/v1/locked-stocks/lock", json={
            "code": "600000",
            "name": "浦发银行",
            "lock_price": 8.50,
            "buy_price": 8.50,
            "volume": 1000,
            "priority": "ACTIVE"
        })
        self.assertEqual(lock_resp.status_code, 200)

        # 检查 predictions 接口返回包含入库股票
        resp = self.client.get("/api/v1/shadow-trading/dock/predictions")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        codes = [item["code"] for item in data.get("items", [])]
        self.assertIn("600000", codes)

if __name__ == '__main__':
    unittest.main()
