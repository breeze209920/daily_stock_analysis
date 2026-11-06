# -*- coding: utf-8 -*-
"""锁定持仓平仓结算：已实现盈亏、费用口径与解锁结算。"""

import json
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import pytest

from src.repositories.locked_stock_repo import LockedStockRepository
from src.storage import DatabaseManager


@pytest.fixture()
def db_manager(tmp_path):
    # 内存库在 StaticPool 连接被回收后即销毁，CI 上会在 session.refresh 时丢表；
    # 用临时文件库保证跨连接的表结构持久。
    DatabaseManager.reset_instance()
    db_url = "sqlite:///" + (tmp_path / "locked_stock.db").as_posix()
    db = DatabaseManager(db_url=db_url)
    yield db
    DatabaseManager.reset_instance()


def _repo(db_manager):
    return LockedStockRepository(db_manager=db_manager)


def _sell(repo, stock_id, price, volume, fee):
    return repo.add_transaction(
        locked_stock_id=stock_id,
        transaction_type='sell',
        trade_date=datetime.now(),
        price=price,
        volume=volume,
        fee=fee,
    )


def test_sell_to_zero_accumulates_realized_pnl_and_unlocks(db_manager):
    repo = _repo(db_manager)
    stock = repo.lock_stock(code='600519', name='贵州茅台', lock_price=110, buy_price=100, volume=1000, priority='N1')

    # 卖出 400 股 @ 108，费用 5 → (108-100)*400 - 5 = 3195
    _sell(repo, stock.id, 108, 400, 5)
    # 清仓卖出剩余 600 @ 112，费用 7 → (112-100)*600 - 7 = 7193
    _sell(repo, stock.id, 112, 600, 7)

    row = repo.get_locked_stock(stock.id)
    assert row.status == 'unlocked'
    assert row.volume == 0
    assert row.total_realized_pnl == pytest.approx(3195 + 7193)
    assert row.buy_fee == 0
    # 结算总盈亏 = 已实现盈亏 - 买入费用（卖出费用已在已实现盈亏内扣除，不重复）
    assert row.total_realized_pnl - row.buy_fee == pytest.approx(10388)


def test_unlock_settles_remaining_position(db_manager):
    repo = _repo(db_manager)
    stock = repo.lock_stock(code='000858', name='五粮液', lock_price=120, buy_price=110, volume=1000, priority='N1')

    row = repo.unlock_stock(stock.id, settle_price=130)
    assert row.status == 'unlocked'
    assert row.volume == 0
    # 剩余持仓结算盈亏 = (130-110)*1000 = 20000
    assert row.total_realized_pnl == pytest.approx(20000)

    settlement = getattr(row, 'settlement', None)
    assert settlement is not None
    assert settlement['settle_price'] == 130
    assert settlement['remaining_pnl'] == pytest.approx(20000)
    assert settlement['settled_total'] == pytest.approx(20000)

    logs = repo.get_logs(stock.id)
    unlock_logs = [log for log in logs if log.action == 'unlock_settle']
    assert unlock_logs
    details = json.loads(unlock_logs[0].details)
    assert details['settled_total'] == pytest.approx(20000)
    assert details['settle_price'] == 130


def test_settlement_deducts_buy_fee_once(db_manager):
    repo = _repo(db_manager)
    stock = repo.lock_stock(code='600036', name='招商银行', lock_price=36, buy_price=35, volume=1000, priority='N1')
    # 追加买入 500 股 @ 33，费用 8 → 加权均价 (35*1000+33*500)/1500
    repo.add_transaction(
        locked_stock_id=stock.id,
        transaction_type='buy',
        trade_date=datetime.now(),
        price=33,
        volume=500,
        fee=8,
    )
    # 卖出 300 股 @ 35，费用 5 → (35-均价)*300 - 5
    _sell(repo, stock.id, 35, 300, 5)

    avg_price = (35 * 1000 + 33 * 500) / 1500
    row = repo.unlock_stock(stock.id, settle_price=36)

    realized_sell = (35 - avg_price) * 300 - 5
    remaining_pnl = (36 - avg_price) * 1200
    assert row.buy_fee == pytest.approx(8)
    assert row.total_fee == pytest.approx(13)
    assert row.total_realized_pnl == pytest.approx(realized_sell + remaining_pnl)
    # 买入费用只扣一次，卖出费用已在 realized 内扣除
    assert row.total_realized_pnl - row.buy_fee == pytest.approx(realized_sell + remaining_pnl - 8)


def test_unlock_uses_lock_price_when_no_settle_price(db_manager):
    repo = _repo(db_manager)
    stock = repo.lock_stock(code='601318', name='中国平安', lock_price=45, buy_price=40, volume=500, priority='N1')

    row = repo.unlock_stock(stock.id)
    assert row.status == 'unlocked'
    assert row.volume == 0
    assert row.total_realized_pnl == pytest.approx((45 - 40) * 500)


def test_unlock_twice_does_not_double_settle(db_manager):
    repo = _repo(db_manager)
    stock = repo.lock_stock(code='000001', name='平安银行', lock_price=12, buy_price=10, volume=1000, priority='N1')

    repo.unlock_stock(stock.id, settle_price=13)
    row = repo.unlock_stock(stock.id, settle_price=20)
    assert row.total_realized_pnl == pytest.approx(3000)  # 第二次不再重复结算
    assert row.volume == 0
    settlement = getattr(row, 'settlement', None)
    assert settlement['remaining_pnl'] == pytest.approx(0)


def test_to_dict_includes_buy_fee_and_settlement(db_manager):
    repo = _repo(db_manager)
    stock = repo.lock_stock(code='600000', name='浦发银行', lock_price=9, buy_price=8, volume=100, priority='N1')

    row = repo.unlock_stock(stock.id, settle_price=10)
    data = row.to_dict()
    assert data['buy_fee'] == 0.0
    assert data['settlement']['settled_total'] == pytest.approx(200)
