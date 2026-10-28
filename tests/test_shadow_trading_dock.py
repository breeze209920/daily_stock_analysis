import os
import shutil
import tempfile
import unittest

from fastapi.testclient import TestClient

from api.app import create_app
from src.config import Config
from src.repositories.locked_stock_repo import LockedStockRepository
from src.storage import DatabaseManager


class ShadowTradingDockTestCase(unittest.TestCase):
    def setUp(self):
        # 「一键清空」会删掉全部 active 持仓与预测行，必须隔离到临时库，
        # 避免 pytest 跑在本机 data/stock_analysis.db 上时误删开发数据。
        self._tmpdir = tempfile.mkdtemp(prefix='dsa-dock-test-')
        os.environ["DATABASE_PATH"] = os.path.join(self._tmpdir, "test.db")
        os.environ["ADMIN_AUTH_ENABLED"] = "false"
        Config.reset_instance()
        DatabaseManager.reset_instance()
        app = create_app()
        self.client = TestClient(app)

    def tearDown(self):
        DatabaseManager.reset_instance()
        Config.reset_instance()
        os.environ.pop("DATABASE_PATH", None)
        shutil.rmtree(self._tmpdir, ignore_errors=True)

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

    def test_delete_dock_predictions_by_code(self):
        # DOCK 按代码去重只展示最新一条，删除必须按代码清理同后缀的全部行且幂等
        db = DatabaseManager.get_instance()
        db.add_tracked_prediction(
            code="600519",
            name="贵州茅台",
            prediction_price=1800.0,
            prediction_score=80.0,
            short_term_prediction="看多",
            mid_term_prediction="看多",
            reason="测试按代码删除",
        )

        # 带 .SH 后缀也能命中裸代码记录
        resp = self.client.delete("/api/v1/shadow-trading/dock/predictions/by-code/600519.SH")
        self.assertEqual(resp.status_code, 200)
        self.assertGreaterEqual(resp.json().get("deleted", 0), 1)
        remaining = [
            item for item in db.get_tracked_predictions(limit=500)
            if str(item.get("code", "")).startswith("600519")
        ]
        self.assertEqual(remaining, [])

        # 幂等：已无记录时仍返回 success
        resp = self.client.delete("/api/v1/shadow-trading/dock/predictions/by-code/600519")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json().get("deleted"), 0)

    def test_clear_all_dock_items(self):
        # 一键清空要同时清掉 active 持仓卡与全部预测卡，unlocked 历史持仓不受影响
        db = DatabaseManager.get_instance()
        db.add_tracked_prediction(
            code="600519",
            name="贵州茅台",
            prediction_price=1800.0,
            prediction_score=80.0,
            short_term_prediction="看多",
            mid_term_prediction="看多",
            reason="测试一键清空",
        )
        repo = LockedStockRepository()
        repo.lock_stock(
            code="600001",
            name="邯郸钢铁",
            lock_price=3.0,
            buy_price=3.0,
            volume=100,
        )

        resp = self.client.delete("/api/v1/shadow-trading/dock/predictions/all")
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertEqual(payload.get("deleted_predictions"), 1)
        self.assertEqual(payload.get("deleted_locked_stocks"), 1)
        self.assertEqual(db.get_tracked_predictions(limit=500), [])
        self.assertEqual(repo.list_locked_stocks(status="active"), [])

        # 幂等：空库再次清空仍返回 success，计数为 0
        resp = self.client.delete("/api/v1/shadow-trading/dock/predictions/all")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json().get("deleted_predictions"), 0)
        self.assertEqual(resp.json().get("deleted_locked_stocks"), 0)


if __name__ == '__main__':
    unittest.main()
