from __future__ import annotations

from decimal import Decimal

from src.sim_trading.accounts import SimAccountService, freeze_cash, get_account_row
from src.sim_trading.database import SimTradingDatabase
from src.sim_trading.models import SimCashLedger, SimOrder


def test_cash_ledger_enriches_freeze_with_order_instrument(tmp_path) -> None:
    SimTradingDatabase.reset_instance()
    database = SimTradingDatabase(db_url=f"sqlite:///{tmp_path / 'sim-ledger.db'}")
    try:
        account = SimAccountService(database).ensure_account(user_id=17)
        with database.transaction(immediate=True) as session:
            account_row = get_account_row(session, int(account["id"]))
            assert account_row is not None
            order = SimOrder(
                account_id=int(account["id"]),
                user_id=17,
                symbol="600519",
                name="贵州茅台",
                market="cn",
                side="buy",
                order_type="market",
                quantity=100,
                reference_price=Decimal("1500.00"),
                status="pending",
                source="auto",
                reason="入选标的且未追高",
            )
            session.add(order)
            session.flush()
            freeze_cash(
                session,
                account_row,
                Decimal("150100.00"),
                ref_id=int(order.id),
            )

        ledger = SimAccountService(database).list_ledger(
            account_id=int(account["id"]),
            user_id=17,
        )
        freeze = ledger[0]
        assert freeze["event_type"] == "freeze"
        assert freeze["symbol"] == "600519"
        assert freeze["name"] == "贵州茅台"
        assert freeze["side"] == "buy"
        assert freeze["quantity"] == 100
        assert freeze["reference_price"] == 1500.0
        assert freeze["source"] == "auto"
        assert freeze["reason"] == "入选标的且未追高"

        with database.transaction(immediate=True) as session:
            legacy = SimCashLedger(
                account_id=int(account["id"]),
                event_type="buy",
                amount=Decimal("-150100.00"),
                cash_after=Decimal("0.00"),
                frozen_after=Decimal("150100.00"),
                ref_type="order",
                ref_id=int(order.id),
                note="下单冻结资金",
            )
            session.add(legacy)
        ledger = SimAccountService(database).list_ledger(
            account_id=int(account["id"]),
            user_id=17,
        )
        assert ledger[0]["event_type"] == "freeze"
    finally:
        SimTradingDatabase.reset_instance()


def test_reset_account_rewrites_initial_capital_to_ledger(tmp_path) -> None:
    SimTradingDatabase.reset_instance()
    database = SimTradingDatabase(db_url=f"sqlite:///{tmp_path / 'sim-reset-ledger.db'}")
    try:
        service = SimAccountService(database)
        account = service.create_account(
            user_id=17,
            name="重置台账测试",
            initial_capital=100000,
        )
        service.deposit(
            account_id=int(account["id"]),
            user_id=17,
            amount=25000,
            note="测试追加入金",
        )
        service.reset_account(
            account_id=int(account["id"]),
            user_id=17,
            initial_capital=120000,
        )

        invariant = service.verify_invariant(account_id=int(account["id"]), user_id=17)
        assert invariant["cash_available"] == 120000.0
        assert invariant["ledger_sum"] == 120000.0
        assert invariant["consistent"] is True

        ledger = service.list_ledger(account_id=int(account["id"]), user_id=17)
        assert ledger[0]["event_type"] == "deposit"
        assert ledger[0]["amount"] == 120000.0
        assert ledger[0]["note"] == "初始化模拟资金入账"
    finally:
        SimTradingDatabase.reset_instance()
