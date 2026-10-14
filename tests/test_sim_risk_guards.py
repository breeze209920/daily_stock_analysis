# -*- coding: utf-8 -*-
"""模拟盘风控护栏回归测试（2026-10-14 复盘修复 P0-1~P0-4）。

覆盖：
- P0-1 单票仓位上限在**成交时**复核（持仓 + 同标的在挂买单 + 本单 > 上限 → 拒单）
- P0-2 自动买单**不跨日**（日切时作废上一日未成交的自动买单）
- P0-3 止损**盘中穿透**判定（当日最低价击穿 / 开盘跳空跌破）
- P0-4 目标位止盈**不得在亏损区**以「止盈」名义卖出
"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from src.sim_trading.accounts import SimAccountService
from src.sim_trading.auto_trader import _intraday_stop_breach
from src.sim_trading.database import SimTradingDatabase
from src.sim_trading.exit_policy import evaluate_exit_decision
from src.sim_trading.models import SimAccount, SimOrder, SimStrategy, utcnow_naive
from src.sim_trading.orders import SimOrderService


def _fresh_db(tmp_path, name: str):
    SimTradingDatabase.reset_instance()
    return SimTradingDatabase(db_url=f"sqlite:///{tmp_path / name}")


def _fixed_bar(price: float = 10.0) -> dict:
    return {"price": price, "prev_close": price * 0.99, "high": price * 1.01,
            "low": price * 0.98, "volume": 1_000_000.0}


# ---------------- P0-1 ----------------
def test_fill_time_position_cap_rejects_second_order(tmp_path, monkeypatch):
    db = _fresh_db(tmp_path, "cap.db")
    try:
        account = SimAccountService(db).ensure_account(user_id=1, initial_capital=100_000)
        with db.transaction(immediate=True) as session:
            strategy = SimStrategy(
                account_id=account["id"], user_id=1, name="cap-test",
                strategy_type="momentum_follow", status="running",
                max_position_pct=0.15, stop_loss_pct=0.04, take_profit_pct=0.1,
            )
            session.add(strategy)
            session.flush()
            strategy_id = int(strategy.id)

        monkeypatch.setattr("src.sim_trading.orders.fetch_reference_bar", lambda code: _fixed_bar(10.0))
        service = SimOrderService(db)

        first = service.place_order(
            account_id=account["id"], user_id=1, symbol="000001", side="buy",
            quantity=1500, order_type="limit", limit_price=10.0, source="auto",
            strategy_id=strategy_id, reason="占满 15% 上限",
        )
        service.settle_pending_orders(account_id=account["id"], user_id=1)
        assert service.list_orders(account_id=account["id"], user_id=1)[0]["status"] == "filled", first

        second = service.place_order(
            account_id=account["id"], user_id=1, symbol="000001", side="buy",
            quantity=1500, order_type="limit", limit_price=10.0, source="auto",
            strategy_id=strategy_id, reason="试图叠加到 30%",
        )
        service.settle_pending_orders(account_id=account["id"], user_id=1)
        st = service.list_orders(account_id=account["id"], user_id=1)
        row = next(o for o in st if o["id"] == second["id"])
        assert row["status"] == "rejected"
        assert "单票仓位上限" in row["error_message"]

        # 持仓只有第一笔的 1,500 股（第二笔未把仓位堆到 30%）
        positions = service.list_positions(account_id=account["id"], user_id=1)
        held = next((p for p in positions if p["symbol"] == "000001"), None)
        assert held is not None and float(held["quantity"]) == 1500.0
    finally:
        SimTradingDatabase.reset_instance()


# ---------------- P0-2 ----------------
def test_stale_auto_buy_expires_on_day_roll(tmp_path):
    db = _fresh_db(tmp_path, "expire.db")
    try:
        account = SimAccountService(db).ensure_account(user_id=2, initial_capital=100_000)
        service = SimOrderService(db)
        order = service.place_order(
            account_id=account["id"], user_id=2, symbol="600737", side="buy",
            quantity=200, order_type="limit", limit_price=15.0, source="auto",
            reason="隔日挂单",
        )
        yesterday = utcnow_naive() - timedelta(days=1)
        with db.transaction(immediate=True) as session:
            row = session.get(SimOrder, int(order["id"]))
            row.created_at = yesterday
            row.status = "pending"
            acct = session.get(SimAccount, int(account["id"]))
            acct.last_roll_date = (date.today() - timedelta(days=1)).isoformat()

        service.settle_pending_orders(account_id=account["id"], user_id=2)
        rows = service.list_orders(account_id=account["id"], user_id=2)
        target = next(o for o in rows if o["id"] == order["id"])
        assert target["status"] == "cancelled"
        assert "日终失效" in target["error_message"]
    finally:
        SimTradingDatabase.reset_instance()


# ---------------- P0-3 ----------------
def test_intraday_stop_breach_uses_today_low_and_gap():
    today = date.today()
    today_frame = pd.DataFrame([
        {"date": today - timedelta(days=1), "open": 10.0, "high": 10.2, "low": 9.9, "close": 10.1},
        {"date": today, "open": 9.6, "high": 9.8, "low": 9.4, "close": 9.7},
    ])
    # 成本 10 → 4% 止损位 9.60；今日开盘 9.60 即触及 → 跳空
    reason = _intraday_stop_breach(today_frame, avg_cost=10.0, stop_loss_pct=0.04)
    assert reason and "跳空" in reason

    # 开盘未破，但盘中最低 9.4 击穿 9.60
    intraday_frame = pd.DataFrame([
        {"date": today, "open": 9.9, "high": 9.95, "low": 9.40, "close": 9.5},
    ])
    reason2 = _intraday_stop_breach(intraday_frame, avg_cost=10.0, stop_loss_pct=0.04)
    assert reason2 and "击穿止损位" in reason2

    # 最后一根不是今天 → 不启用（避免拿历史 bar 误触发）
    hist = pd.DataFrame([
        {"date": today - timedelta(days=3), "open": 10.0, "high": 10.1, "low": 8.0, "close": 8.2},
    ])
    assert _intraday_stop_breach(hist, avg_cost=10.0, stop_loss_pct=0.04) is None

    # 未击穿 → None
    ok = pd.DataFrame([{"date": today, "open": 10.0, "high": 10.1, "low": 9.8, "close": 9.9}])
    assert _intraday_stop_breach(ok, avg_cost=10.0, stop_loss_pct=0.04) is None


# ---------------- P0-4 ----------------
def test_pred_target_take_profit_requires_profit_over_cost():
    frame = pd.DataFrame([{"date": date.today(), "open": 28.0, "high": 29.2, "low": 27.9, "close": 29.0}])
    base = dict(stop_loss_pct=0.04, take_profit_pct=0.25, frame=frame)

    # 成本 29.65（浮亏 -2.33%，未触及 4% 止损）、预测高位 28.96（低于成本）
    # → 不得以「止盈」名义卖出（修复前会在此卖出）
    loss_side = evaluate_exit_decision(
        avg_cost=29.65, current_price=28.96, params={"pred_high": 28.96}, **base
    )
    assert loss_side["triggered"] is False

    # 成本 28.0、预测高位 28.96（高于成本）→ 正常触发目标位止盈
    profit_side = evaluate_exit_decision(
        avg_cost=28.0, current_price=28.96, params={"pred_high": 28.96}, **base
    )
    assert profit_side["triggered"] is True
    assert profit_side["condition"] == "pred_target_take_profit"


# ---------------- 四价执行缓冲（非对称，台账证据驱动） ----------------
def test_aligned_limit_uses_asymmetric_buffers():
    """买侧向上、卖侧向下各留缓冲，且卖侧缓冲显著更大。

    证据（600623 近一月台账）：最高包住率 0%（预测最高 3/3 低于实际最高）、
    最低包住率 100%（预测最低 3/3 低于实际最低）→ 压在预测值上必然买不进/卖不出。
    """
    from src.sim_trading.prediction_levels import (
        DEFAULT_BUY_TOL_PCT,
        DEFAULT_SELL_TOL_PCT,
        aligned_limit,
    )

    levels = {"low": 10.0, "high": 11.0}
    assert aligned_limit("buy", levels) == round(10.0 * (1 + DEFAULT_BUY_TOL_PCT / 100), 2)
    assert aligned_limit("sell", levels) == round(11.0 * (1 - DEFAULT_SELL_TOL_PCT / 100), 2)
    assert DEFAULT_SELL_TOL_PCT > DEFAULT_BUY_TOL_PCT

    # 显式 tol_pct 时两侧都用该值（保持调用方原语义）
    assert aligned_limit("buy", levels, tol_pct=0.3) == 10.03
    assert aligned_limit("sell", levels, tol_pct=0.3) == 10.97

    # 预测缺失 / 降级 → None（不产出可成交价）
    assert aligned_limit("buy", {"low": 10.0, "degraded": True}) is None
    assert aligned_limit("sell", None) is None
