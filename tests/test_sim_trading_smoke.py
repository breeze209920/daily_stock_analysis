"""模拟交易台冒烟测试：账户 → 下单 → 撤单 → 成交 → 持仓 → 成交记录 → 资金流水。

目标是用一条最小链路覆盖「人工交易」的关键状态迁移，确保基础可用性；
行情部分用本地 reference bar 替身，不依赖网络。
"""

from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI

from api.deps import require_platform_user
from api.v1.endpoints import sim as sim_endpoints
from src.sim_trading.accounts import SimAccountService
from src.sim_trading.database import SimTradingDatabase
from src.sim_trading.models import SimAccount
from src.sim_trading.orders import SimOrderError, SimOrderService


def _reference(price: float = 10.0, *, market_open: bool = True) -> dict:
    return {
        "price": price,
        "prev_close": price - 0.1,
        "high": price * 1.05,
        "low": price * 0.95,
        "volume": 1_000_000.0,
        "source": "realtime",
        "market_open": market_open,
        "bar_date": date.today().isoformat(),
        "is_stale": False,
    }


def test_sim_desk_smoke_account_order_cancel_fill_position_trade_ledger(tmp_path, monkeypatch):
    SimTradingDatabase.reset_instance()
    db = SimTradingDatabase(db_url=f"sqlite:///{tmp_path / 'sim-smoke.db'}")
    try:
        monkeypatch.setattr(
            "src.sim_trading.orders.fetch_reference_bar",
            lambda _code: _reference(10.0),
        )
        accounts = SimAccountService(db)
        orders = SimOrderService(db)
        account = accounts.ensure_account(user_id=1, initial_capital=100_000)
        account_id = int(account["id"])

        # 1) 开户后资金就绪，可用于下单
        snapshot = accounts.get_account(account_id=account_id, user_id=1)
        assert snapshot["cash_available"] == 100_000

        # 2) 限价未达 → 挂单 → 冻结资金 → 撤单 → 资金解冻
        pending = orders.place_order(
            account_id=account_id,
            user_id=1,
            symbol="600000",
            side="buy",
            quantity=100,
            order_type="limit",
            limit_price=9.50,
            source="manual",
        )
        assert pending["status"] == "pending"
        frozen = accounts.get_account(account_id=account_id, user_id=1)
        assert frozen["cash_available"] < 100_000
        orders.cancel_order(account_id=account_id, user_id=1, order_id=pending["id"])
        restored = accounts.get_account(account_id=account_id, user_id=1)
        assert restored["cash_available"] == 100_000
        assert orders.list_orders(account_id=account_id, user_id=1, status="cancelled")

        # 3) 限价可达 → 成交 → 持仓 / 成交记录
        buy = orders.place_order(
            account_id=account_id,
            user_id=1,
            symbol="600000",
            side="buy",
            quantity=100,
            order_type="limit",
            limit_price=10.10,
            source="manual",
        )
        assert buy["status"] in {"pending", "partially_filled", "filled"}
        orders.settle_pending_orders(account_id=account_id, user_id=1)
        positions = orders.list_positions(account_id=account_id, user_id=1)
        assert any(row["symbol"] == "600000" and row["quantity"] == 100 for row in positions)
        trades = orders.list_trades(account_id=account_id, user_id=1)
        assert any(row["symbol"] == "600000" and row["side"] == "buy" for row in trades)

        # 4) 当日买入受 T+1 保护；模拟下一交易日解冻后卖出 → 成交记录补齐 → 资金流水可追踪
        with pytest.raises(SimOrderError):
            orders.place_order(
                account_id=account_id,
                user_id=1,
                symbol="600000",
                side="sell",
                quantity=100,
                order_type="limit",
                limit_price=9.90,
                source="manual",
            )
        with db.transaction(immediate=True) as session:
            row = session.get(SimAccount, account_id)
            row.last_roll_date = (date.today() - timedelta(days=1)).isoformat()
        orders.settle_pending_orders(account_id=account_id, user_id=1)

        sell = orders.place_order(
            account_id=account_id,
            user_id=1,
            symbol="600000",
            side="sell",
            quantity=100,
            order_type="limit",
            limit_price=9.90,
            source="manual",
        )
        assert sell["status"] in {"pending", "partially_filled", "filled"}
        orders.settle_pending_orders(account_id=account_id, user_id=1)
        assert not any(
            row["symbol"] == "600000" and row["quantity"] > 0
            for row in orders.list_positions(account_id=account_id, user_id=1)
        )
        trades = orders.list_trades(account_id=account_id, user_id=1)
        assert any(row["symbol"] == "600000" and row["side"] == "sell" for row in trades)

        ledger = accounts.list_ledger(account_id=account_id, user_id=1)
        events = {row["event_type"] for row in ledger}
        assert {"freeze", "unfreeze", "buy", "sell"} & events
        assert accounts.verify_invariant(account_id=account_id, user_id=1)["consistent"] is True
    finally:
        SimTradingDatabase.reset_instance()


def _api_app(with_actor: bool) -> FastAPI:
    app = FastAPI()
    app.include_router(sim_endpoints.router, prefix="/api/v1/sim")
    if with_actor:
        # 模拟「已登录」：平台单用户/本地模式下 actor 由依赖注入解析
        app.dependency_overrides[require_platform_user] = lambda: SimpleNamespace(id=1)
    return app


def test_sim_desk_api_smoke_session_order_cancel_position_trade_ledger(tmp_path, monkeypatch):
    """API 层冒烟：登录门禁 → 账户 → 下单 → 撤单 → 成交 → 持仓/成交/资金/对账。"""
    # 延迟导入：conftest 会在收集阶段替换 fastapi.testclient.TestClient，
    # 放在模块顶部会作为 `TestClient` 属性被 pytest 误识别成测试类。
    from fastapi.testclient import TestClient

    monkeypatch.setenv("SIM_TRADING_DATABASE_URL", f"sqlite:///{tmp_path / 'sim-api-smoke.db'}")
    SimTradingDatabase.reset_instance()
    monkeypatch.setattr(
        "src.sim_trading.orders.fetch_reference_bar",
        lambda _code: _reference(10.0),
    )
    try:
        # 0) 登录/会话：本地单用户模式无需会话即可进入并自动开户；
        #    平台多用户模式下该接口由 require_platform_user 返回 401（由 api 层单测覆盖）。
        local = TestClient(_api_app(with_actor=False)).get("/api/v1/sim/account")
        assert local.status_code == 200 and local.json().get("id")

        client = TestClient(_api_app(with_actor=True))
        account = client.get("/api/v1/sim/account").json()
        account_id = int(account["id"])
        assert account["cash_available"] == 100_000

        # 1) 下单 → 挂单 → 撤单，资金回到初始值
        created = client.post(
            f"/api/v1/sim/accounts/{account_id}/orders",
            json={
                "symbol": "600000",
                "side": "buy",
                "quantity": 100,
                "order_type": "limit",
                "limit_price": 9.5,
            },
        )
        assert created.status_code == 200, created.text
        order = created.json()
        assert order["status"] == "pending"
        assert client.get(f"/api/v1/sim/accounts/{account_id}/orders").json()
        cancelled = client.post(
            f"/api/v1/sim/accounts/{account_id}/orders/{order['id']}/cancel"
        )
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["status"] == "cancelled"
        assert client.get(f"/api/v1/sim/accounts/{account_id}").json()["cash_available"] == 100_000

        # 2) 成交买入 → 持仓 / 成交记录
        buy = client.post(
            f"/api/v1/sim/accounts/{account_id}/orders",
            json={
                "symbol": "600000",
                "side": "buy",
                "quantity": 100,
                "order_type": "limit",
                "limit_price": 10.1,
            },
        )
        assert buy.status_code == 200, buy.text
        assert client.post(f"/api/v1/sim/accounts/{account_id}/orders/settle").status_code == 200
        positions = client.get(f"/api/v1/sim/accounts/{account_id}/positions").json()
        assert any(row["symbol"] == "600000" and row["quantity"] == 100 for row in positions)
        trades = client.get(f"/api/v1/sim/accounts/{account_id}/trades").json()
        assert any(row["symbol"] == "600000" and row["side"] == "buy" for row in trades)

        # 3) 行情刷新（用本地 reference bar 替身）不报错
        refreshed = client.post(f"/api/v1/sim/accounts/{account_id}/positions/refresh")
        assert refreshed.status_code == 200, refreshed.text

        # 4) 资金流水与对账
        ledger = client.get(f"/api/v1/sim/accounts/{account_id}/ledger").json()
        assert ledger
        reconcile = client.get(f"/api/v1/sim/accounts/{account_id}/reconcile").json()
        assert reconcile.get("consistent") is True
    finally:
        SimTradingDatabase.reset_instance()
