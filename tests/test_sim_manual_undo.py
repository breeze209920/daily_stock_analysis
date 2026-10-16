# -*- coding: utf-8 -*-
"""人工买入建仓单「10 分钟内撤销建仓」回归测试。

覆盖：
- 窗口内撤销：订单保留并标记 cancelled、持仓与资金回滚、流水新增 undo_buy、资金不变量通过、干预记录新增；
- 超窗拒绝：订单 / 持仓 / 资金完全不变；
- 非人工（auto）已成交买单、人工已成交卖出 → 拒绝（不在本期范围）；
- 尽力回滚：窗口内已部分卖出 → 按剩余持仓回滚，差额不回滚；
- 持仓已清空 → 不报错，回滚量为 0；
- 挂卖冻结保护：回滚量被 `quantity - frozen_quantity` 限制，不变量仍成立。
"""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from src.sim_trading.accounts import SimAccountService
from src.sim_trading.database import SimTradingDatabase
from src.sim_trading.models import SimOrder, SimPosition, utcnow_naive
from src.sim_trading.orders import SimOrderError, SimOrderService


def _fresh_db(tmp_path, name: str):
    SimTradingDatabase.reset_instance()
    return SimTradingDatabase(db_url=f"sqlite:///{tmp_path / name}")


def _fixed_bar(price: float = 10.0) -> dict:
    return {"price": price, "prev_close": price * 0.99, "high": price * 1.01,
            "low": price * 0.98, "volume": 1_000_000.0}


def _place_manual_buy(service: SimOrderService, account_id: int, *, quantity: int = 1000,
                      user_id: int = 1, symbol: str = "600519") -> dict:
    return service.place_order(
        account_id=account_id, user_id=user_id, symbol=symbol, side="buy",
        quantity=quantity, order_type="market", source="manual",
        name="测试股", reason="人工建仓",
    )


# ---------------- 窗口内撤销 ----------------
def test_undo_within_window_reverts_position_and_cash(tmp_path, monkeypatch):
    db = _fresh_db(tmp_path, "undo-ok.db")
    try:
        account = SimAccountService(db).ensure_account(user_id=1, initial_capital=100_000)
        monkeypatch.setattr("src.sim_trading.orders.fetch_reference_bar", lambda code: _fixed_bar(10.0))
        service = SimOrderService(db)

        order = _place_manual_buy(service, account["id"])
        assert order["status"] == "filled"
        assert order["quantity_filled"] == 1000.0
        acct_svc = SimAccountService(db)
        cash_before_undo = acct_svc.get_account(account_id=account["id"], user_id=1)["cash_available"]

        result = service.cancel_order(account_id=account["id"], user_id=1, order_id=order["id"])

        # 订单保留并标记为已撤销，成交信息清零
        assert result["status"] == "cancelled"
        assert result["quantity_filled"] == 0.0
        assert result["filled_at"] is None
        assert result["reverted_quantity"] == 1000.0
        assert result["revert_partial"] is False

        # 委托列表需能识别「被撤销建仓的单」并带上可读原因（前端说明列直接展示）
        listed = service.list_orders(account_id=account["id"], user_id=1)
        row = next(item for item in listed if item["id"] == order["id"])
        assert row["undo_reverted"] is True
        assert "10 分钟内撤销建仓" in (row["undo_detail"] or "")

        # 持仓回滚干净
        assert service.list_positions(account_id=account["id"], user_id=1) == []

        # 资金退回买入成本 1000*10 + 手续费（notional 10000 → 最低佣金 5）
        cash_after = acct_svc.get_account(account_id=account["id"], user_id=1)["cash_available"]
        assert cash_after == pytest.approx(cash_before_undo + 10_005.0, abs=1e-6)
        assert cash_after == pytest.approx(100_000.0, abs=1e-6)

        # 新增一条 undo_buy 反向流水，并带标的（ref_type=order 富化）
        ledger = acct_svc.list_ledger(account_id=account["id"], user_id=1)
        assert ledger[0]["event_type"] == "undo_buy"
        assert ledger[0]["amount"] == pytest.approx(10_005.0, abs=1e-6)
        assert ledger[0]["symbol"] == "600519"

        # 资金不变量：流水合计 == 可用余额
        invariant = acct_svc.verify_invariant(account_id=account["id"], user_id=1)
        assert invariant["consistent"] is True

        # 干预记录：新增 buy:undo
        interventions = service.list_interventions(account_id=account["id"], user_id=1)
        assert any(row["action"] == "buy:undo" for row in interventions)
        assert len(interventions) >= 2  # 买入 1 条 + 撤销 1 条
    finally:
        SimTradingDatabase.reset_instance()


# ---------------- 超窗拒绝 ----------------
def test_undo_rejected_after_window(tmp_path, monkeypatch):
    db = _fresh_db(tmp_path, "undo-expired.db")
    try:
        account = SimAccountService(db).ensure_account(user_id=1, initial_capital=100_000)
        monkeypatch.setattr("src.sim_trading.orders.fetch_reference_bar", lambda code: _fixed_bar(10.0))
        service = SimOrderService(db)
        order = _place_manual_buy(service, account["id"])
        assert order["status"] == "filled"

        # 把成交时间改到 11 分钟前（超过 600 秒窗口）
        with db.transaction(immediate=True) as session:
            row = session.get(SimOrder, int(order["id"]))
            row.filled_at = utcnow_naive() - timedelta(minutes=11)

        acct_svc = SimAccountService(db)
        orders_before = service.list_orders(account_id=account["id"], user_id=1)
        positions_before = service.list_positions(account_id=account["id"], user_id=1)
        cash_before = acct_svc.get_account(account_id=account["id"], user_id=1)["cash_available"]

        with pytest.raises(SimOrderError) as exc:
            service.cancel_order(account_id=account["id"], user_id=1, order_id=order["id"])
        # 超窗给专门的错误码，前端据此提示「已超过撤销窗口」而不是笼统的不可撤单
        assert exc.value.code == "undo_window_expired"

        # 订单 / 持仓 / 资金完全不变
        orders_after = service.list_orders(account_id=account["id"], user_id=1)
        assert orders_after == orders_before
        assert orders_after[0]["status"] == "filled"
        assert orders_after[0]["quantity_filled"] == 1000.0
        # 超窗未撤销的单不得被标记为已撤销
        assert orders_after[0]["undo_reverted"] is False
        assert orders_after[0]["undo_detail"] is None
        assert service.list_positions(account_id=account["id"], user_id=1) == positions_before
        assert acct_svc.get_account(account_id=account["id"], user_id=1)["cash_available"] == cash_before
    finally:
        SimTradingDatabase.reset_instance()


# ---------------- 非人工买单拒绝 ----------------
def test_undo_rejected_for_auto_source(tmp_path, monkeypatch):
    db = _fresh_db(tmp_path, "undo-auto.db")
    try:
        account = SimAccountService(db).ensure_account(user_id=1, initial_capital=100_000)
        monkeypatch.setattr("src.sim_trading.orders.fetch_reference_bar", lambda code: _fixed_bar(10.0))
        service = SimOrderService(db)
        order = service.place_order(
            account_id=account["id"], user_id=1, symbol="600519", side="buy",
            quantity=1000, order_type="market", source="auto", name="测试股", reason="自动建仓",
        )
        assert order["status"] == "filled"

        with pytest.raises(SimOrderError) as exc:
            service.cancel_order(account_id=account["id"], user_id=1, order_id=order["id"])
        assert exc.value.code == "order_not_cancellable"
    finally:
        SimTradingDatabase.reset_instance()


# ---------------- 人工卖出拒绝 ----------------
def test_undo_rejected_for_manual_sell(tmp_path, monkeypatch):
    db = _fresh_db(tmp_path, "undo-sell.db")
    try:
        account = SimAccountService(db).ensure_account(user_id=1, initial_capital=100_000)
        monkeypatch.setattr("src.sim_trading.orders.fetch_reference_bar", lambda code: _fixed_bar(10.0))
        service = SimOrderService(db)
        buy = _place_manual_buy(service, account["id"])
        assert buy["status"] == "filled"

        # 模拟 T+1 已解冻，构造可卖持仓后人工卖出并成交
        with db.transaction(immediate=True) as session:
            pos = session.scalar(
                select(SimPosition).where(
                    SimPosition.account_id == int(account["id"]),
                    SimPosition.symbol == "600519",
                )
            )
            pos.quantity = 1000.0
            pos.available_quantity = 1000.0

        sell = service.place_order(
            account_id=account["id"], user_id=1, symbol="600519", side="sell",
            quantity=1000, order_type="market", source="manual", name="测试股", reason="人工卖出",
        )
        assert sell["status"] == "filled"

        with pytest.raises(SimOrderError) as exc:
            service.cancel_order(account_id=account["id"], user_id=1, order_id=sell["id"])
        assert exc.value.code == "order_not_cancellable"
    finally:
        SimTradingDatabase.reset_instance()


# ---------------- 尽力回滚：窗口内已部分卖出 ----------------
def test_undo_partial_when_position_partly_sold(tmp_path, monkeypatch):
    db = _fresh_db(tmp_path, "undo-partial.db")
    try:
        account = SimAccountService(db).ensure_account(user_id=1, initial_capital=100_000)
        monkeypatch.setattr("src.sim_trading.orders.fetch_reference_bar", lambda code: _fixed_bar(10.0))
        service = SimOrderService(db)
        order = _place_manual_buy(service, account["id"])
        assert order["status"] == "filled"

        # 窗口内已卖出 300 股 → 持仓只剩 700
        with db.transaction(immediate=True) as session:
            pos = session.scalar(
                select(SimPosition).where(
                    SimPosition.account_id == int(account["id"]),
                    SimPosition.symbol == "600519",
                )
            )
            pos.quantity = 700.0

        acct_svc = SimAccountService(db)
        cash_before = acct_svc.get_account(account_id=account["id"], user_id=1)["cash_available"]
        result = service.cancel_order(account_id=account["id"], user_id=1, order_id=order["id"])

        assert result["status"] == "cancelled"
        assert result["reverted_quantity"] == 700.0
        assert result["revert_partial"] is True
        assert "差额 300" in result["error_message"]

        # 只退回 700 股对应金额 + 按比例手续费（700*10 + 5*0.7）
        cash_after = acct_svc.get_account(account_id=account["id"], user_id=1)["cash_available"]
        assert cash_after == pytest.approx(cash_before + 7003.5, abs=1e-6)
        assert service.list_positions(account_id=account["id"], user_id=1) == []
        assert acct_svc.verify_invariant(account_id=account["id"], user_id=1)["consistent"] is True
    finally:
        SimTradingDatabase.reset_instance()


# ---------------- 持仓已被清空 ----------------
def test_undo_with_cleared_position_does_not_error(tmp_path, monkeypatch):
    db = _fresh_db(tmp_path, "undo-cleared.db")
    try:
        account = SimAccountService(db).ensure_account(user_id=1, initial_capital=100_000)
        monkeypatch.setattr("src.sim_trading.orders.fetch_reference_bar", lambda code: _fixed_bar(10.0))
        service = SimOrderService(db)
        order = _place_manual_buy(service, account["id"])
        assert order["status"] == "filled"

        # 窗口内持仓已被清仓
        with db.transaction(immediate=True) as session:
            pos = session.scalar(
                select(SimPosition).where(
                    SimPosition.account_id == int(account["id"]),
                    SimPosition.symbol == "600519",
                )
            )
            session.delete(pos)

        acct_svc = SimAccountService(db)
        cash_before = acct_svc.get_account(account_id=account["id"], user_id=1)["cash_available"]
        result = service.cancel_order(account_id=account["id"], user_id=1, order_id=order["id"])

        assert result["status"] == "cancelled"
        assert result["reverted_quantity"] == 0.0
        assert result["revert_partial"] is True
        assert "持仓已不存在" in result["error_message"]
        # 资金不回滚
        assert acct_svc.get_account(account_id=account["id"], user_id=1)["cash_available"] == cash_before
        assert acct_svc.verify_invariant(account_id=account["id"], user_id=1)["consistent"] is True
    finally:
        SimTradingDatabase.reset_instance()


# ---------------- 挂卖冻结保护 ----------------
def test_undo_respects_frozen_quantity(tmp_path, monkeypatch):
    db = _fresh_db(tmp_path, "undo-frozen.db")
    try:
        account = SimAccountService(db).ensure_account(user_id=1, initial_capital=100_000)
        monkeypatch.setattr("src.sim_trading.orders.fetch_reference_bar", lambda code: _fixed_bar(10.0))
        service = SimOrderService(db)
        order = _place_manual_buy(service, account["id"])
        assert order["status"] == "filled"

        # 持仓挂卖冻结 400 股（不可被撤销回滚）
        with db.transaction(immediate=True) as session:
            pos = session.scalar(
                select(SimPosition).where(
                    SimPosition.account_id == int(account["id"]),
                    SimPosition.symbol == "600519",
                )
            )
            pos.frozen_quantity = 400.0
            pos.available_quantity = 0.0

        result = service.cancel_order(account_id=account["id"], user_id=1, order_id=order["id"])
        assert result["reverted_quantity"] == 600.0
        assert result["revert_partial"] is True

        positions = service.list_positions(account_id=account["id"], user_id=1)
        assert len(positions) == 1
        held = positions[0]
        assert held["quantity"] == pytest.approx(400.0, abs=1e-6)
        assert held["frozen_quantity"] == pytest.approx(400.0, abs=1e-6)
        assert held["avg_cost"] == pytest.approx(10.0, abs=1e-6)
        # 不变量：持仓数量 >= 可用 + 冻结
        assert held["quantity"] >= held["available_quantity"] + held["frozen_quantity"]
        assert SimAccountService(db).verify_invariant(
            account_id=account["id"], user_id=1
        )["consistent"] is True
    finally:
        SimTradingDatabase.reset_instance()
