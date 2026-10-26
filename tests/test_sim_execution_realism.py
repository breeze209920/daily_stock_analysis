from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from src.sim_trading.accounts import SimAccountService
from src.sim_trading.database import SimTradingDatabase
from src.sim_trading.models import SimPosition
from src.sim_trading.orders import SimOrderService
from src.sim_trading.prediction_levels import fetch_levels
from src.sim_trading.pricing import SimQuote, fetch_reference_bar, normalize_daily_frame


def _fresh_db(tmp_path, name: str):
    SimTradingDatabase.reset_instance()
    return SimTradingDatabase(db_url=f"sqlite:///{tmp_path / name}")


def _reference(
    *,
    price: float,
    high: float,
    low: float,
    source: str = "realtime",
    market_open: bool = True,
    bar_date: str | None = None,
    is_stale: bool = False,
) -> dict:
    return {
        "price": price,
        "prev_close": price - 0.1,
        "high": high,
        "low": low,
        "volume": 1_000_000.0,
        "source": source,
        "market_open": market_open,
        "bar_date": bar_date or date.today().isoformat(),
        "is_stale": is_stale,
    }


def test_limit_buy_uses_current_price_not_after_the_fact_daily_low(tmp_path, monkeypatch):
    db = _fresh_db(tmp_path, "buy-realism.db")
    try:
        account = SimAccountService(db).ensure_account(user_id=1, initial_capital=100_000)
        monkeypatch.setattr(
            "src.sim_trading.orders.fetch_reference_bar",
            lambda _code: _reference(price=10.20, high=10.50, low=9.50),
        )

        order = SimOrderService(db).place_order(
            account_id=account["id"],
            user_id=1,
            symbol="600000",
            side="buy",
            quantity=100,
            order_type="limit",
            limit_price=10.00,
            source="auto",
        )

        assert order["status"] == "pending"
        assert order["avg_fill_price"] == 0.0
        assert "限价未达" in order["error_message"]
    finally:
        SimTradingDatabase.reset_instance()


def test_limit_sell_uses_current_price_not_after_the_fact_daily_high(tmp_path, monkeypatch):
    db = _fresh_db(tmp_path, "sell-realism.db")
    try:
        account = SimAccountService(db).ensure_account(user_id=1, initial_capital=100_000)
        service = SimOrderService(db)
        with db.transaction(immediate=True) as session:
            session.add(
                SimPosition(
                    account_id=int(account["id"]),
                    symbol="600000",
                    name="浦发银行",
                    market="cn",
                    quantity=100,
                    available_quantity=100,
                    avg_cost=10.0,
                    last_price=10.0,
                )
            )
        monkeypatch.setattr(
            "src.sim_trading.orders.fetch_reference_bar",
            lambda _code: _reference(price=10.00, high=10.80, low=9.90),
        )

        order = service.place_order(
            account_id=account["id"],
            user_id=1,
            symbol="600000",
            side="sell",
            quantity=100,
            order_type="limit",
            limit_price=10.50,
            source="auto",
        )

        assert order["status"] == "pending"
        assert order["avg_fill_price"] == 0.0
    finally:
        SimTradingDatabase.reset_instance()


def test_daily_fallback_can_mark_prices_but_cannot_fill_orders(tmp_path, monkeypatch):
    db = _fresh_db(tmp_path, "daily-fallback.db")
    try:
        account = SimAccountService(db).ensure_account(user_id=1, initial_capital=100_000)
        monkeypatch.setattr(
            "src.sim_trading.orders.fetch_reference_bar",
            lambda _code: _reference(
                price=9.80,
                high=10.20,
                low=9.50,
                source="daily",
                is_stale=True,
            ),
        )

        order = SimOrderService(db).place_order(
            account_id=account["id"],
            user_id=1,
            symbol="600000",
            side="buy",
            quantity=100,
            order_type="limit",
            limit_price=10.00,
            source="auto",
        )

        assert order["status"] == "pending"
        assert order["reference_source"] == "daily"
        assert "不能作为实时成交价" in order["error_message"]
    finally:
        SimTradingDatabase.reset_instance()


def test_previous_day_provider_quote_is_marked_stale(monkeypatch):
    previous_day = (date.today() - timedelta(days=1)).isoformat()
    monkeypatch.setattr(
        "src.sim_trading.pricing.fetch_quote",
        lambda code: SimQuote(
            symbol=code,
            name="test",
            price=10.0,
            prev_close=9.9,
            open_price=9.95,
            high=10.1,
            low=9.9,
            volume=1_000,
            pct_chg=1.0,
            provider_timestamp=f"{previous_day}T10:00:00+08:00",
        ),
    )

    reference = fetch_reference_bar("600000")

    assert reference["source"] == "realtime"
    assert reference["is_stale"] is True


def test_prediction_order_cannot_fill_before_its_target_date(tmp_path, monkeypatch):
    db = _fresh_db(tmp_path, "target-date.db")
    try:
        account = SimAccountService(db).ensure_account(user_id=1, initial_capital=100_000)
        target = (date.today() + timedelta(days=1)).isoformat()
        monkeypatch.setattr(
            "src.sim_trading.orders.fetch_reference_bar",
            lambda _code: _reference(price=9.80, high=10.10, low=9.60),
        )

        order = SimOrderService(db).place_order(
            account_id=account["id"],
            user_id=1,
            symbol="600000",
            side="buy",
            quantity=100,
            order_type="limit",
            limit_price=10.00,
            effective_date=target,
            source="auto",
        )

        assert order["status"] == "pending"
        assert order["effective_date"] == target
        assert "尚未到预测目标交易日" in order["error_message"]
    finally:
        SimTradingDatabase.reset_instance()


def test_expired_prediction_order_is_cancelled_without_a_fill(tmp_path, monkeypatch):
    db = _fresh_db(tmp_path, "expired-target.db")
    try:
        account = SimAccountService(db).ensure_account(user_id=1, initial_capital=100_000)
        target = (date.today() - timedelta(days=1)).isoformat()
        monkeypatch.setattr(
            "src.sim_trading.orders.fetch_reference_bar",
            lambda _code: _reference(price=9.80, high=10.10, low=9.60),
        )
        service = SimOrderService(db)

        order = service.place_order(
            account_id=account["id"],
            user_id=1,
            symbol="600000",
            side="buy",
            quantity=100,
            order_type="limit",
            limit_price=10.00,
            effective_date=target,
            source="auto",
        )
        service.settle_pending_orders(account_id=account["id"], user_id=1)

        saved = next(
            item
            for item in service.list_orders(account_id=account["id"], user_id=1)
            if item["id"] == order["id"]
        )
        assert saved["status"] == "cancelled"
        assert service.list_trades(account_id=account["id"], user_id=1) == []
    finally:
        SimTradingDatabase.reset_instance()


def test_daily_frame_drops_physically_invalid_ohlc_rows():
    frame = pd.DataFrame(
        [
            {
                "date": "2026-10-21",
                "open": 10.0,
                "high": 10.5,
                "low": 9.8,
                "close": 10.2,
                "volume": 100,
            },
            {
                "date": "2026-10-22",
                "open": 10.2,
                "high": 10.1,
                "low": 9.9,
                "close": 10.0,
                "volume": 100,
            },
        ]
    )

    normalized = normalize_daily_frame(frame)

    assert len(normalized) == 1
    assert normalized.iloc[0]["date"].date().isoformat() == "2026-10-21"


def _patch_forecast(monkeypatch, *, as_of: str, target: str, ohlc: dict[str, float]):
    from src.services.kronos.service import forecast_service

    monkeypatch.setattr(
        forecast_service,
        "forecast_klines",
        lambda *args, **kwargs: {
            "success": True,
            "as_of_date": as_of,
            "next_trading_date": target,
            "summary": {
                "next_day_open": ohlc["open"],
                "next_day_high": ohlc["high"],
                "next_day_low": ohlc["low"],
                "next_day_close": ohlc["close"],
                "data_source": "test",
                "data_freshness": {"intraday_degraded": False},
            },
        },
    )


def test_prediction_levels_require_complete_physical_ohlc(monkeypatch):
    _patch_forecast(
        monkeypatch,
        as_of="2026-10-22",
        target="2026-10-23",
        ohlc={"open": 10.0, "high": 9.9, "low": 9.8, "close": 10.1},
    )

    assert fetch_levels("600000", use_cache=False) is None


def test_prediction_levels_reject_stale_target_date(monkeypatch):
    _patch_forecast(
        monkeypatch,
        as_of="2026-10-22",
        target="2026-10-22",
        ohlc={"open": 10.0, "high": 10.5, "low": 9.8, "close": 10.2},
    )

    assert fetch_levels("600000", use_cache=False) is None


def test_prediction_levels_carry_target_date_and_full_ohlc(monkeypatch):
    _patch_forecast(
        monkeypatch,
        as_of="2026-10-22",
        target="2026-10-23",
        ohlc={"open": 10.0, "high": 10.5, "low": 9.8, "close": 10.2},
    )

    levels = fetch_levels("600000", use_cache=False)

    assert levels is not None
    assert levels["target_date"] == "2026-10-23"
    assert levels["open"] == 10.0
    assert levels["high"] == 10.5
    assert levels["low"] == 9.8
    assert levels["close"] == 10.2
