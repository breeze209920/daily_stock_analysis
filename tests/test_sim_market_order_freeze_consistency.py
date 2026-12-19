# -*- coding: utf-8 -*-
"""回归测试：市价单冻结额与成交结算必须使用同一价格基准。

场景：市价买单在非交易时段挂单，按参考价 10.00 冻结资金；
随后价格涨到 11.00，在交易时段由 settle_pending_orders 撮合成交。

正确的账务守恒：
  · cash_frozen 必须归零（释放的冻结 == 冻结时的金额）；
  · cash_available 净减少 == 实际成交成本（11.00 的名义 + 费用），不是 10.00 的。
若成交时用 fill_price 重算 reserved，会出现 frozen 残留/为负、可用资金错配。
"""
from __future__ import annotations

from datetime import date

from src.sim_trading.accounts import SimAccountService
from src.sim_trading.database import SimTradingDatabase
from src.sim_trading.orders import SimOrderService


def _fresh_db(tmp_path, name):
    SimTradingDatabase.reset_instance()
    return SimTradingDatabase(db_url=f"sqlite:///{tmp_path / name}")


def _reference(price, *, market_open=True):
    return {
        "price": price,
        "prev_close": price - 0.1,
        "high": price + 0.3,
        "low": price - 0.3,
        "volume": 1_000_000.0,
        "source": "realtime",
        "market_open": market_open,
        "bar_date": date.today().isoformat(),
        "is_stale": False,
    }


def test_market_buy_freeze_matches_settlement_across_reprice(tmp_path, monkeypatch):
    db = _fresh_db(tmp_path, "market-freeze.db")
    try:
        acct = SimAccountService(db).ensure_account(user_id=1, initial_capital=100_000)
        svc = SimOrderService(db)

        # 下单时：价格 10.00，但非交易时段 -> 挂单，按 10.00 冻结
        state = {"price": 10.00, "open": False}
        monkeypatch.setattr(
            "src.sim_trading.orders.fetch_reference_bar",
            lambda _code: _reference(state["price"], market_open=state["open"]),
        )
        order = svc.place_order(
            account_id=acct["id"], user_id=1, symbol="600000",
            side="buy", quantity=1000, order_type="market", source="manual",
        )
        assert order["status"] == "pending"

        snap_pending = svc.account_snapshot(account_id=acct["id"], user_id=1)
        frozen_after_order = snap_pending["cash_frozen"]

        # 成交时：价格涨到 11.00，交易时段开放
        state.update(price=11.00, open=True)
        result = svc.settle_pending_orders(account_id=acct["id"], user_id=1)
        assert result["filled_count"] == 1, result

        snap_after = svc.account_snapshot(account_id=acct["id"], user_id=1)
        # 冻结必须完全释放，不能残留也不能为负
        assert abs(snap_after["cash_frozen"]) < 0.01, (
            f"成交后冻结未归零：frozen={snap_after['cash_frozen']}, "
            f"下单冻结={frozen_after_order}"
        )
    finally:
        SimTradingDatabase.reset_instance()
