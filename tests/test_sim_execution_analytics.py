# -*- coding: utf-8 -*-
"""人工 vs 自动执行质量对比 + 人工下单智能校验/推荐 的单测。"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from src.sim_trading.accounts import SimAccountService
from src.sim_trading.database import SimTradingDatabase
from src.sim_trading.execution_analytics import (
    SimExecutionAnalyticsService,
    signed_slippage_bp,
    summarize_execution,
)
from src.sim_trading.order_advisor import OrderIntent, evaluate_order, snap_price
from src.sim_trading.orders import SimOrderService

NOW = datetime(2026, 10, 15, 10, 0, 0)


def _order(
    *,
    source: str,
    status: str = "filled",
    side: str = "buy",
    order_type: str = "market",
    quantity: float = 1000,
    fill: float | None = None,
    reference: float | None = 10.0,
    latency_s: float = 1.0,
    fee: float = 3.0,
    pnl: float = 0.0,
    symbol: str = "600519",
    name: str = "贵州茅台",
    reason: str = "测试",
) -> dict:
    return {
        "source": source,
        "status": status,
        "side": side,
        "order_type": order_type,
        "quantity": quantity,
        "quantity_filled": quantity if status == "filled" else 0.0,
        "reference_price": reference,
        "avg_fill_price": (reference if fill is None else fill) if status == "filled" else 0.0,
        "fee": fee if status == "filled" else 0.0,
        "realized_pnl": pnl,
        "symbol": symbol,
        "name": name,
        "reason": reason,
        "error_message": "" if status == "filled" else "价格未触发",
        "created_at": NOW,
        "filled_at": NOW + timedelta(seconds=latency_s) if status == "filled" else None,
    }


# ----------------------------------------------------------------------
# 滑点口径
# ----------------------------------------------------------------------


def test_signed_slippage_is_positive_when_unfavourable():
    assert signed_slippage_bp({"side": "buy", "reference_price": 10.0, "avg_fill_price": 10.01}) == pytest.approx(10.0)
    assert signed_slippage_bp({"side": "sell", "reference_price": 10.0, "avg_fill_price": 9.99}) == pytest.approx(10.0)
    # 有利方向为负
    assert signed_slippage_bp({"side": "buy", "reference_price": 10.0, "avg_fill_price": 9.99}) == pytest.approx(-10.0)
    # 缺参考价 → 不臆造
    assert signed_slippage_bp({"side": "buy", "reference_price": None, "avg_fill_price": 10.0}) is None
    assert signed_slippage_bp({"side": "buy", "reference_price": 0, "avg_fill_price": 10.0}) is None


# ----------------------------------------------------------------------
# 汇总：人工 vs 自动
# ----------------------------------------------------------------------


def test_summarize_compares_manual_and_auto_metrics():
    rows = [
        _order(source="manual", latency_s=1.0, fill=10.02, fee=3.0),
        _order(source="manual", latency_s=2.0, fill=10.01, fee=3.0),
        _order(source="manual", latency_s=3.0, fill=10.03, fee=3.0),
        _order(source="manual", latency_s=4.0, fill=10.04, fee=3.0),
        _order(source="manual", latency_s=5.0, fill=10.05, fee=3.0),
        _order(source="auto", latency_s=10.0, fill=10.20, fee=6.0),
        _order(source="auto", latency_s=12.0, fill=10.25, fee=6.0),
        _order(source="auto", latency_s=14.0, fill=10.30, fee=6.0),
        _order(source="auto", latency_s=16.0, fill=10.35, fee=6.0),
        _order(source="auto", latency_s=18.0, fill=10.40, fee=6.0),
        _order(source="auto", status="cancelled", quantity=500, latency_s=0, reference=10.0),
    ]
    payload = summarize_execution(rows)

    manual = payload["sources"]["manual"]
    auto = payload["sources"]["auto"]
    assert manual["orders"] == 5 and auto["orders"] == 6
    assert manual["latency"]["median_seconds"] == pytest.approx(3.0)
    assert auto["latency"]["median_seconds"] == pytest.approx(14.0)
    assert manual["slippage"]["median_abs_bp"] == pytest.approx(30.0, abs=1.0)
    assert auto["slippage"]["median_abs_bp"] == pytest.approx(300.0, abs=1.0)
    assert manual["status"]["fill_rate"] == pytest.approx(1.0)
    assert auto["status"]["fill_rate"] == pytest.approx(5 / 6, abs=1e-4)
    assert auto["status"]["cancel_rate"] == pytest.approx(1 / 6, abs=1e-4)
    assert payload["rejections"]["auto"][0]["count"] == 1
    verdict = payload["verdict"]
    assert verdict["overall"] == "manual"
    assert any("成交效率" in note for note in verdict["notes"])
    assert any("滑点" in note for note in verdict["notes"])


def test_summarize_refuses_verdict_on_small_sample_and_counts_missing_trail():
    rows = [
        _order(source="manual", status="filled", reference=None),  # 缺参考价
        _order(source="auto", status="filled", latency_s=0.0),
        _order(source="auto", status="filled", symbol="000001"),
    ]
    payload = summarize_execution(rows)

    assert payload["verdict"]["overall"] == "tie"
    assert any("样本不足" in note for note in payload["verdict"]["notes"])
    assert payload["trail_integrity"]["missing_reference_price"] == 1
    assert payload["sources"]["manual"]["slippage"]["missing"] == 1
    assert payload["sources"]["manual"]["slippage"]["n"] == 0


def test_shared_symbols_only_include_both_sides():
    rows = [
        _order(source="manual", symbol="600519"),
        _order(source="auto", symbol="600519"),
        _order(source="manual", symbol="000001"),
        _order(source="auto", symbol="300750"),
    ]
    payload = summarize_execution(rows)
    assert [item["symbol"] for item in payload["shared_symbols"]] == ["600519"]
    assert payload["daily"]["manual"][0]["date"].startswith("2026-10-15")


# ----------------------------------------------------------------------
# 下单校验与推荐
# ----------------------------------------------------------------------


def test_snap_price_uses_half_up():
    assert snap_price(10.005) == pytest.approx(10.01)
    assert snap_price(10.004) == pytest.approx(10.00)


def test_advisor_rejects_illegal_inputs():
    advice = evaluate_order(
        OrderIntent(symbol="60051", side="buy", quantity=150, reference_price=10.0, available_cash=10_000)
    )
    assert advice.ok is False
    assert any("6 位" in msg for msg in advice.errors)
    assert any("整数倍" in msg for msg in advice.errors)

    sell_too_much = evaluate_order(
        OrderIntent(
            symbol="600519", side="sell", quantity=1000, reference_price=10.0, position_quantity=500
        )
    )
    assert sell_too_much.ok is False
    assert any("超过持仓" in msg for msg in sell_too_much.errors)

    limit_without_price = evaluate_order(
        OrderIntent(symbol="600519", side="buy", quantity=100, reference_price=10.0, order_type="limit")
    )
    assert limit_without_price.ok is False
    assert any("必须填写委托价" in msg for msg in limit_without_price.errors)


def test_advisor_rejects_limit_price_beyond_board_band_and_flags_cash_shortage():
    out_of_band = evaluate_order(
        OrderIntent(
            symbol="600519",
            side="buy",
            quantity=100,
            reference_price=10.0,
            order_type="limit",
            limit_price=12.0,  # 主板 ±10% → 上限 11.00
            available_cash=100_000,
        )
    )
    assert out_of_band.ok is False
    assert any("超出该板块涨跌停区间" in msg for msg in out_of_band.errors)
    assert out_of_band.limit_band["upper"] == pytest.approx(11.0)

    poor = evaluate_order(
        OrderIntent(symbol="600519", side="buy", quantity=1000, reference_price=10.0, available_cash=5_000)
    )
    assert poor.ok is False
    assert any("可用资金不足" in msg for msg in poor.errors)
    assert any("最多可买" in msg for msg in poor.warnings)
    assert poor.recommended_quantity == 400


def test_advisor_recommends_limit_on_volatility_and_market_when_calm():
    volatile = evaluate_order(
        OrderIntent(
            symbol="600519",
            side="buy",
            quantity=100,
            reference_price=11.5,
            prev_close=10.0,  # 当日 +15%
            available_cash=100_000,
        )
    )
    assert volatile.recommended_order_type == "limit"
    assert any("波动较大" in reason for reason in volatile.reasons)
    assert any("滑点" in warning for warning in volatile.warnings)

    calm = evaluate_order(
        OrderIntent(
            symbol="600519",
            side="buy",
            quantity=100,
            reference_price=10.05,
            prev_close=10.0,
            available_cash=100_000,
        )
    )
    assert calm.recommended_order_type == "market"
    assert any("市价单可保证即时成交" in reason for reason in calm.reasons)

    near = evaluate_order(
        OrderIntent(
            symbol="600519",
            side="buy",
            quantity=100,
            reference_price=10.05,
            prev_close=10.0,
            order_type="limit",
            limit_price=10.06,
            available_cash=100_000,
        )
    )
    assert near.recommended_order_type == "limit"
    assert any("贴近现价" in reason for reason in near.reasons)


def test_advisor_warns_on_concentration_and_near_limit_up():
    heavy = evaluate_order(
        OrderIntent(
            symbol="600519",
            side="buy",
            quantity=500,
            reference_price=10.0,
            prev_close=9.9,
            available_cash=10_000,
        )
    )
    assert heavy.ok is True
    assert any("集中度" in warning for warning in heavy.warnings)

    near_limit = evaluate_order(
        OrderIntent(
            symbol="600519",
            side="buy",
            quantity=100,
            reference_price=11.0,  # 涨停价
            prev_close=10.0,
            available_cash=100_000,
        )
    )
    assert any("接近涨停价" in warning for warning in near_limit.warnings)


def test_execution_endpoints_contract(tmp_path, monkeypatch):
    """两个新接口的 HTTP 契约（自建 app + 覆盖鉴权依赖，不依赖线上服务）。"""
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.v1.endpoints import sim_execution

    db = _fresh_db(tmp_path, "api.db")
    try:
        account = SimAccountService(db).ensure_account(user_id=7, initial_capital=200_000)
        monkeypatch.setattr("src.sim_trading.orders.fetch_reference_bar", lambda code: _fixed_bar(10.0))
        monkeypatch.setattr("src.sim_trading.pricing.fetch_reference_bar", lambda code: _fixed_bar(10.0))
        # 端点内部用的是默认单例库；测试里把它指向临时库（避免与其它用例的单例 URL 冲突）。
        monkeypatch.setattr(
            sim_execution, "SimOrderService", lambda *a, **kw: SimOrderService(db)
        )
        monkeypatch.setattr(
            sim_execution,
            "SimExecutionAnalyticsService",
            lambda *a, **kw: SimExecutionAnalyticsService(db),
        )
        service = SimOrderService(db)
        service.place_order(
            account_id=account["id"], user_id=7, symbol="600519", side="buy",
            quantity=1000, order_type="market", source="manual", reason="人工",
        )
        service.place_order(
            account_id=account["id"], user_id=7, symbol="600519", side="buy",
            quantity=500, order_type="limit", limit_price=10.0, source="auto", reason="自动",
        )
        service.settle_pending_orders(account_id=account["id"], user_id=7)

        app = FastAPI()
        app.include_router(sim_execution.router, prefix="/api/v1/sim")
        app.dependency_overrides[sim_execution.require_platform_user] = lambda: SimpleNamespace(id=7)
        client = TestClient(app)

        response = client.get(f"/api/v1/sim/accounts/{account['id']}/execution-comparison")
        assert response.status_code == 200
        payload = response.json()
        assert payload["sampled_orders"] == 2
        assert payload["sources"]["manual"]["orders"] == 1
        assert payload["verdict"]["overall_label"]

        advice = client.post(
            f"/api/v1/sim/accounts/{account['id']}/order-advice",
            json={"symbol": "600519", "side": "buy", "quantity": 100, "order_type": "market"},
        )
        assert advice.status_code == 200
        body = advice.json()
        assert body["ok"] is True, body
        assert body["recommended_order_type"] in {"market", "limit"}
        assert body["market_available"] is True
        # 涨跌停以昨收为基准：9.9 × 1.1 = 10.89（参考价 10.0 只作参考）
        assert body["limit_band"]["upper"] == pytest.approx(10.89)
        assert body["available_cash"] > 0
    finally:
        SimTradingDatabase.reset_instance()


# ----------------------------------------------------------------------
# 服务层：真实库
# ----------------------------------------------------------------------


def _fresh_db(tmp_path, name: str):
    SimTradingDatabase.reset_instance()
    return SimTradingDatabase(db_url=f"sqlite:///{tmp_path / name}")


def _fixed_bar(price: float = 10.0) -> dict:
    return {
        "price": price,
        "prev_close": price * 0.99,
        "high": price * 1.01,
        "low": price * 0.98,
        "volume": 1_000_000.0,
    }


def test_service_compares_manual_and_auto_from_database(tmp_path, monkeypatch):
    db = _fresh_db(tmp_path, "analytics.db")
    try:
        account = SimAccountService(db).ensure_account(user_id=7, initial_capital=200_000)
        monkeypatch.setattr("src.sim_trading.orders.fetch_reference_bar", lambda code: _fixed_bar(10.0))
        service = SimOrderService(db)

        manual = service.place_order(
            account_id=account["id"],
            user_id=7,
            symbol="600519",
            side="buy",
            quantity=1000,
            order_type="market",
            source="manual",
            reason="人工建仓",
        )
        service.settle_pending_orders(account_id=account["id"], user_id=7)
        auto = service.place_order(
            account_id=account["id"],
            user_id=7,
            symbol="600519",
            side="buy",
            quantity=500,
            order_type="limit",
            limit_price=10.0,
            source="auto",
            reason="自动建仓",
        )
        service.settle_pending_orders(account_id=account["id"], user_id=7)

        payload = SimExecutionAnalyticsService(db).comparison(account_id=account["id"], user_id=7)
        assert payload["sampled_orders"] == 2
        assert payload["sources"]["manual"]["orders"] == 1
        assert payload["sources"]["auto"]["orders"] == 1
        for source in ("manual", "auto"):
            block = payload["sources"][source]
            assert block["status"]["filled"] == 1
            assert block["latency"]["n"] == 1
            assert block["slippage"]["n"] == 1
        assert payload["trades"]["manual"]["trades"] == 1
        assert payload["trades"]["auto"]["trades"] == 1
        assert manual["id"] != auto["id"]
    finally:
        SimTradingDatabase.reset_instance()
