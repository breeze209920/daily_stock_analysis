# -*- coding: utf-8 -*-
"""P5 回归测试：暗盘（T+0 影子交易）绩效不再使用硬编码假值。

覆盖 ``ShadowTradingService.get_dock_settlement_analytics``：

- 收益率分母改为真实累计投入本金（原先写死 100000）；
- 最大回撤按平仓顺序的已实现盈亏曲线计算（原先写死 3.42）；
- 无亏损样本时盈亏比为 0（原先用 2.50 兜底）；
- 成交明细不再输出编造的 ``signal_type`` / ``win_probability``。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from src.services.shadow_trading_service import (
    ShadowTradingService,
    _realized_max_drawdown_pct,
)


class _FakeScalars:
    def __init__(self, rows):
        self._rows = list(rows)

    def all(self):
        return list(self._rows)


class _FakeResult:
    def __init__(self, rows):
        self._rows = list(rows)

    def scalars(self):
        return _FakeScalars(self._rows)


class _FakeSession:
    def __init__(self, rows):
        self._rows = list(rows)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        del exc_type, exc, traceback
        return False

    def execute(self, _statement):
        return _FakeResult(self._rows)


class _FakeDatabaseManager:
    def __init__(self, rows):
        self._rows = list(rows)

    def get_session(self):
        return _FakeSession(self._rows)


def _stock(
    *,
    identifier: int,
    code: str,
    buy_price: float,
    volume: float,
    realized_pnl: float,
    status: str,
    unlocked_offset_days: int,
):
    locked_at = datetime(2026, 9, 1, 15, 0, 0)
    return SimpleNamespace(
        id=identifier,
        code=code,
        name=code,
        status=status,
        buy_price=buy_price,
        lock_price=buy_price,
        volume=volume,
        total_realized_pnl=realized_pnl,
        locked_at=locked_at,
        unlocked_at=locked_at + timedelta(days=unlocked_offset_days),
    )


def _service(monkeypatch: pytest.MonkeyPatch, rows) -> ShadowTradingService:
    monkeypatch.setattr(
        "src.services.shadow_trading_service.DatabaseManager.get_instance",
        staticmethod(lambda: _FakeDatabaseManager(rows)),
    )
    return ShadowTradingService()


def test_max_drawdown_helper_walks_realized_curve() -> None:
    base = datetime(2026, 9, 1)
    curve = [
        (base + timedelta(days=3), 500.0),
        (base + timedelta(days=1), 1000.0),
        (base + timedelta(days=2), -800.0),
    ]
    assert _realized_max_drawdown_pct(closed_curve=curve, base_capital=26000.0) == 2.96
    assert _realized_max_drawdown_pct(closed_curve=[], base_capital=26000.0) == 0.0
    assert _realized_max_drawdown_pct(closed_curve=curve, base_capital=0.0) == 0.0


def test_settlement_analytics_uses_real_capital_and_curve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        _stock(
            identifier=4,
            code="000004",
            buy_price=100.0,
            volume=30,
            realized_pnl=0.0,
            status="locked",
            unlocked_offset_days=0,
        ),
        _stock(
            identifier=3,
            code="000003",
            buy_price=100.0,
            volume=50,
            realized_pnl=500.0,
            status="unlocked",
            unlocked_offset_days=3,
        ),
        _stock(
            identifier=2,
            code="000002",
            buy_price=80.0,
            volume=100,
            realized_pnl=-800.0,
            status="unlocked",
            unlocked_offset_days=2,
        ),
        _stock(
            identifier=1,
            code="000001",
            buy_price=100.0,
            volume=100,
            realized_pnl=1000.0,
            status="unlocked",
            unlocked_offset_days=1,
        ),
    ]
    report = _service(monkeypatch, rows).get_dock_settlement_analytics()
    summary = report["summary"]

    # 累计投入本金 = 10000 + 8000 + 5000 + 3000 = 26000
    assert summary["total_pnl"] == 700.0
    assert summary["total_pnl_pct"] == 2.69
    assert summary["win_rate"] == 66.7
    assert summary["winning_trades"] == 2
    assert summary["losing_trades"] == 1
    assert summary["avg_win"] == 750.0
    assert summary["avg_loss"] == 800.0
    assert summary["win_loss_ratio"] == 0.94
    assert summary["max_drawdown"] == 2.96
    assert summary["total_trades"] == 4

    for trade in report["trades"]:
        assert "signal_type" not in trade
        assert "win_probability" not in trade
    open_trade = next(trade for trade in report["trades"] if trade["code"] == "000004")
    assert open_trade["status"] == "OPEN"


def test_win_loss_ratio_is_zero_without_losses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        _stock(
            identifier=1,
            code="000001",
            buy_price=100.0,
            volume=100,
            realized_pnl=1000.0,
            status="unlocked",
            unlocked_offset_days=1,
        )
    ]
    summary = _service(monkeypatch, rows).get_dock_settlement_analytics()["summary"]
    assert summary["win_loss_ratio"] == 0.0
    assert summary["win_rate"] == 100.0
    assert summary["max_drawdown"] == 0.0
    assert summary["total_pnl_pct"] == 10.0


def test_empty_book_is_all_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    report = _service(monkeypatch, []).get_dock_settlement_analytics()
    assert report["summary"]["total_pnl_pct"] == 0.0
    assert report["summary"]["max_drawdown"] == 0.0
    assert report["summary"]["win_loss_ratio"] == 0.0
    assert report["trades"] == []
