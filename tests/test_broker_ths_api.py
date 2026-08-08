# -*- coding: utf-8 -*-
"""THS broker node 对接测试：schema、主系统服务映射、API 路由。"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from api.v1.endpoints.broker_ths import router as broker_ths_router
from api.v1.schemas.broker import (
    BrokerCancelRequest,
    BrokerEntrust,
    BrokerLoginRequest,
    BrokerOrderRequest,
    BrokerOrderResponse,
    BrokerPosition,
    BrokerTrade,
)
from src.services.broker.ths_broker_service import (
    BrokerNodeError,
    ThsBrokerService,
    _find,
    ths_service_instance,
)
from src.services.broker.ths_risk_controller import RiskControlError, ThsRiskController


def _make_client() -> TestClient:
    app = FastAPI()
    app.include_router(broker_ths_router, prefix="/api/v1/broker/ths")
    return TestClient(app)


# ---------------------------------------------------------------- schema
class TestSchemas:
    def test_order_request_validation(self):
        with pytest.raises(ValidationError):
            BrokerOrderRequest(security="600519", price=-1, amount=100)
        with pytest.raises(ValidationError):
            BrokerOrderRequest(security="600519", price=10, amount=0)
        req = BrokerOrderRequest(security="600519", price=10.5, amount=100)
        assert req.security == "600519"

    def test_cancel_request(self):
        req = BrokerCancelRequest(entrust_no="123456")
        assert req.entrust_no == "123456"

    def test_entrust_and_trade_defaults(self):
        entrust = BrokerEntrust(symbol="600519")
        assert entrust.amount == 0 and entrust.status == ""
        trade = BrokerTrade(symbol="600519", price=100, amount=100)
        assert trade.amount_money == 0.0


# ---------------------------------------------------------------- 服务映射
class TestServiceMapping:
    def test_find_handles_full_width_parens(self):
        item = {"盈亏比例（%）": "1.5", "证券代码": "600519"}
        assert _find(item, "盈亏比例(%)") == "1.5"
        assert _find(item, "证券代码") == "600519"
        with pytest.raises(BrokerNodeError):
            _find(item, "不存在的字段")

    def test_account_mapping_no_mock_fallback(self, monkeypatch):
        svc = ThsBrokerService()
        svc.is_connected = True
        monkeypatch.setattr(
            svc,
            "_request",
            lambda *a, **k: {
                "总资产": "150000.00",
                "可用金额": "25000.00",
                "股票市值": "125000.00",
                "资金余额": "25000.00",
                "浮动盈亏": "1500.00",
            },
        )
        info = svc.get_account_info()
        assert info.total_asset == 150000.0
        assert info.available_cash == 25000.0
        assert info.market_value == 125000.0
        assert info.total_profit == 1500.0

    def test_account_mapping_derives_profit(self, monkeypatch):
        svc = ThsBrokerService()
        svc.is_connected = True
        monkeypatch.setattr(
            svc,
            "_request",
            lambda *a, **k: {
                "总资产": "150000.00",
                "可用金额": "25000.00",
                "股票市值": "125000.00",
                "资金余额": "25000.00",
            },
        )
        info = svc.get_account_info()
        assert info.total_profit == pytest.approx(0.0)

    def test_account_missing_field_raises(self, monkeypatch):
        svc = ThsBrokerService()
        svc.is_connected = True
        monkeypatch.setattr(svc, "_request", lambda *a, **k: {"可用金额": "25000.00"})
        with pytest.raises(BrokerNodeError, match="总资产"):
            svc.get_account_info()

    def test_positions_mapping(self, monkeypatch):
        svc = ThsBrokerService()
        svc.is_connected = True
        monkeypatch.setattr(
            svc,
            "_request",
            lambda *a, **k: [
                {
                    "证券代码": "600519",
                    "证券名称": "贵州茅台",
                    "股票余额": "100",
                    "可用余额": "50",
                    "成本价": "1000.00",
                    "市价": "1200.00",
                    "市值": "120000.00",
                    "浮动盈亏": "20000.00",
                    "盈亏比例（%）": "20.00",
                }
            ],
        )
        positions = svc.get_positions()
        assert len(positions) == 1
        p = positions[0]
        assert isinstance(p, BrokerPosition)
        assert p.symbol == "600519"
        assert p.amount == 100
        assert p.available_amount == 50
        assert p.floating_profit_rate == 20.0

    def test_buy_posts_order_and_returns_entrust_no(self, monkeypatch):
        svc = ThsBrokerService()
        svc.is_connected = True
        captured = {}

        def fake_request(method, path, **kwargs):
            captured["method"] = method
            captured["path"] = path
            captured["json"] = kwargs.get("json")
            return {"message": "委托成功", "entrust_no": "888888"}

        monkeypatch.setattr(svc, "_request", fake_request)
        res = svc.buy(BrokerOrderRequest(security="600519", price=100.0, amount=100))
        assert captured == {
            "method": "POST",
            "path": "/api/node/buy",
            "json": {"security": "600519", "price": 100.0, "amount": 100},
        }
        assert isinstance(res, BrokerOrderResponse)
        assert res.order_id == "888888"
        assert res.success is True

    def test_auto_trade_goes_through_server_risk(self, monkeypatch, tmp_path):
        import tempfile

        svc = ThsBrokerService()
        svc.is_connected = True
        ctrl = ThsRiskController(
            state_file=str(tmp_path / "risk.json"),
            max_amount_per_order=500,
            daily_order_limit=5,
        )
        monkeypatch.setattr(
            "src.services.broker.ths_broker_service.ths_risk_controller", ctrl
        )
        # 超限自动委托被服务端拦截
        with pytest.raises(RiskControlError, match="超过上限"):
            svc.buy(BrokerOrderRequest(security="600519", price=10, amount=100), auto_trade=True)
        # 通过风控的自动委托正常提交并登记
        monkeypatch.setattr(
            svc,
            "_request",
            lambda *a, **k: {"message": "委托成功", "entrust_no": "888"},
        )
        res = svc.buy(BrokerOrderRequest(security="600519", price=1, amount=100), auto_trade=True)
        assert res.order_id == "888"
        assert ctrl.status()["order_count"] == 1
        # 手动委托不受自动风控约束
        monkeypatch.setattr(
            "src.services.broker.ths_broker_service.ths_risk_controller",
            ThsRiskController(state_file=str(tmp_path / "risk2.json"), max_amount_per_order=1),
        )
        res2 = svc.buy(BrokerOrderRequest(security="600519", price=10, amount=100), auto_trade=False)
        assert res2.success is True

    def test_disconnected_raises(self):
        svc = ThsBrokerService()
        svc.is_connected = False
        with pytest.raises(BrokerNodeError, match="not connected"):
            svc.get_account_info()

    def test_login_requires_real_connectivity(self, monkeypatch):
        svc = ThsBrokerService()
        monkeypatch.setattr(
            svc, "_request", lambda *a, **k: {"client_type": "ths", "client_exe": "C:\\\\ths\\\\xiadan.exe"}
        )
        assert svc.login(BrokerLoginRequest()) is True
        assert svc.is_connected is True

        def fail(*a, **k):
            raise BrokerNodeError("节点不可达")

        monkeypatch.setattr(svc, "_request", fail)
        assert svc.login(BrokerLoginRequest()) is False
        assert svc.is_connected is False


# ---------------------------------------------------------------- API 路由
class TestBrokerApi:
    def test_login_endpoint_ok(self, monkeypatch):
        client = _make_client()
        fake = MagicMock()
        fake.login.return_value = True
        monkeypatch.setattr(
            "api.v1.endpoints.broker_ths.ths_service_instance", fake
        )
        res = client.post(
            "/api/v1/broker/ths/login",
            json={"broker_type": "ths", "account": "demo"},
        )
        assert res.status_code == 200
        assert res.json()["success"] is True

    def test_login_endpoint_failure(self, monkeypatch):
        client = _make_client()
        fake = MagicMock()
        fake.login.return_value = False
        monkeypatch.setattr(
            "api.v1.endpoints.broker_ths.ths_service_instance", fake
        )
        res = client.post("/api/v1/broker/ths/login", json={})
        assert res.status_code == 200
        assert res.json()["success"] is False

    def test_account_endpoint_maps_data(self, monkeypatch):
        client = _make_client()
        fake = MagicMock()
        fake.get_account_info.return_value = {
            "total_asset": 150000.0,
            "available_cash": 25000.0,
            "market_value": 125000.0,
            "total_profit": 1500.0,
        }
        monkeypatch.setattr(
            "api.v1.endpoints.broker_ths.ths_service_instance", fake
        )
        res = client.get("/api/v1/broker/ths/account")
        assert res.status_code == 200
        assert res.json()["total_asset"] == 150000.0

    def test_buy_endpoint_passes_request(self, monkeypatch):
        client = _make_client()
        fake = MagicMock()
        fake.buy.return_value = BrokerOrderResponse(success=True, message="委托成功", order_id="888")
        monkeypatch.setattr(
            "api.v1.endpoints.broker_ths.ths_service_instance", fake
        )
        res = client.post(
            "/api/v1/broker/ths/buy",
            json={"security": "600519", "price": 100.0, "amount": 100},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["order_id"] == "888"
        order = fake.buy.call_args.args[0]
        assert order.security == "600519"

    def test_buy_endpoint_validation(self, monkeypatch):
        client = _make_client()
        res = client.post(
            "/api/v1/broker/ths/buy",
            json={"security": "600519", "price": -1, "amount": 100},
        )
        assert res.status_code == 422

    def test_orders_and_trades_endpoints(self, monkeypatch):
        client = _make_client()
        fake = MagicMock()
        fake.get_orders.return_value = [BrokerEntrust(symbol="600519", entrust_no="1")]
        fake.get_trades.return_value = [BrokerTrade(symbol="600519", price=100, amount=100)]
        monkeypatch.setattr(
            "api.v1.endpoints.broker_ths.ths_service_instance", fake
        )
        orders = client.get("/api/v1/broker/ths/orders")
        assert orders.status_code == 200
        assert orders.json()[0]["symbol"] == "600519"
        trades = client.get("/api/v1/broker/ths/trades")
        assert trades.status_code == 200
        assert trades.json()[0]["price"] == 100.0

    def test_risk_status_endpoint(self, monkeypatch):
        client = _make_client()
        fake = MagicMock()
        fake.risk_status.return_value = {"order_count": 0, "daily_order_limit": 10}
        monkeypatch.setattr(
            "api.v1.endpoints.broker_ths.ths_service_instance", fake
        )
        res = client.get("/api/v1/broker/ths/risk")
        assert res.status_code == 200
        assert res.json()["daily_order_limit"] == 10

    def test_auto_trade_risk_block_maps_to_429(self, monkeypatch):
        client = _make_client()
        fake = MagicMock()
        fake.buy.side_effect = RiskControlError("单笔自动委托金额超过上限，已拦截")
        monkeypatch.setattr(
            "api.v1.endpoints.broker_ths.ths_service_instance", fake
        )
        res = client.post(
            "/api/v1/broker/ths/buy",
            json={"security": "600519", "price": 10, "amount": 100, "auto_trade": True},
        )
        assert res.status_code == 429
        assert "已拦截" in res.json()["detail"]

    def test_node_error_maps_to_502(self, monkeypatch):
        client = _make_client()
        fake = MagicMock()
        fake.get_account_info.side_effect = BrokerNodeError("节点不可达")
        monkeypatch.setattr(
            "api.v1.endpoints.broker_ths.ths_service_instance", fake
        )
        res = client.get("/api/v1/broker/ths/account")
        assert res.status_code == 502
        assert "节点不可达" in res.json()["detail"]
