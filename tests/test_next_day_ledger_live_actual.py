# -*- coding: utf-8 -*-
"""下一交易日台账：仓库缺当日 bar 时的行情快照兜底，以及「落库即回填」。

真实背景（2026-10-12）：全市场增量刷新被上游限流/风控拖住，整轮 0 行入库，
``data/warehouse.duckdb`` 的 ``daily_bars`` 停在上一交易日。次日预测照常生成
（锚点就是当日收盘价），但台账里当日那条却一直显示「待核对」——真实四价其实早就到手了。
"""
from __future__ import annotations

from datetime import date, timedelta

from src.services.kronos import next_day_ledger as ndl

_TODAY = date.today().isoformat()
_PREV = (date.today() - timedelta(days=1)).isoformat()
_NEXT = (date.today() + timedelta(days=1)).isoformat()
_QUOTE = {"open": 19.25, "high": 21.38, "low": 18.83, "close": 18.86}


def _seed_ledger(db_path, monkeypatch, *, code="002805", target=None, as_of=None):
    target = target or _TODAY
    as_of = as_of or _PREV
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(db_path))
    conn = ndl._connect()
    try:
        conn.execute(
            "INSERT INTO next_day_forecasts (stock_code, stock_name, as_of_date, target_date,"
            " predicted_at, anchor_close, shrink_k, pred_open, pred_high, pred_low, pred_close,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (code, "A", as_of, target, as_of + "T17:00:00", 19.44, 1.0,
             19.69, 20.72, 19.13, 20.71, as_of + "T17:00:00"),
        )
        conn.commit()
    finally:
        conn.close()
    ndl._live_actual_cache.clear()


def _row(db_path, code="002805", target=None):
    rows = ndl.list_recent(code=code, days=30)
    target = target or _TODAY
    return [r for r in rows if r["target_date"] == target][0]


class _Quote:
    def __init__(self, *, open_price=19.25, high=21.38, low=18.83, price=18.86):
        self.open_price = open_price
        self.high = high
        self.low = low
        self.price = price


def _fake_manager(quote):
    class _Manager:
        def get_realtime_quote(self, code, **kwargs):
            return quote

    return _Manager


def test_load_actual_prefers_warehouse(monkeypatch):
    monkeypatch.setattr(
        ndl, "_load_actual_from_warehouse",
        lambda code, day: {"open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5},
    )
    called = []
    monkeypatch.setattr(ndl, "_load_actual_live", lambda code, day: called.append((code, day)))

    assert ndl._load_actual("002805", _TODAY)["close"] == 1.5
    assert called == []


def test_load_actual_falls_back_to_quote_on_latest_closed_session(monkeypatch):
    monkeypatch.setattr(ndl, "_load_actual_from_warehouse", lambda code, day: None)
    monkeypatch.setattr(ndl, "_is_latest_closed_session", lambda code, day: True)
    monkeypatch.setattr(ndl, "_live_quote_session_day", lambda code: _TODAY)
    monkeypatch.setattr(ndl, "_fetch_live_actual", lambda code: dict(_QUOTE))
    ndl._live_actual_cache.clear()

    assert ndl._load_actual("002805", _TODAY) == _QUOTE


def test_load_actual_rejects_quote_when_session_is_a_later_day(monkeypatch):
    """盘中快照属于「今天」，套到昨天那行就是错日回填（2026-10-29 事故根因）。"""
    monkeypatch.setattr(ndl, "_load_actual_from_warehouse", lambda code, day: None)
    monkeypatch.setattr(ndl, "_is_latest_closed_session", lambda code, day: True)
    monkeypatch.setattr(ndl, "_live_quote_session_day", lambda code: _TODAY)
    called = []
    monkeypatch.setattr(ndl, "_fetch_live_actual", lambda code: called.append(code))
    ndl._live_actual_cache.clear()

    assert ndl._load_actual("002805", _PREV) is None
    assert called == []


def test_load_actual_ignores_quote_for_an_older_target_day(monkeypatch):
    """行情快照只代表最近一个交易日，套到更早的日期上就是张冠李戴。"""
    monkeypatch.setattr(ndl, "_load_actual_from_warehouse", lambda code, day: None)
    monkeypatch.setattr(ndl, "_is_latest_closed_session", lambda code, day: False)
    called = []
    monkeypatch.setattr(ndl, "_fetch_live_actual", lambda code: called.append(code))
    ndl._live_actual_cache.clear()

    assert ndl._load_actual("002805", _PREV) is None
    assert called == []


def test_load_actual_skips_quote_when_fallback_disabled(monkeypatch):
    monkeypatch.setattr(ndl, "_load_actual_from_warehouse", lambda code, day: None)
    monkeypatch.setattr(ndl, "_is_latest_closed_session", lambda code, day: True)
    monkeypatch.setattr(ndl, "_LIVE_ACTUAL_ENABLED", False)
    ndl._live_actual_cache.clear()

    assert ndl._load_actual("002805", _TODAY) is None


def test_fetch_live_actual_accepts_consistent_quote(monkeypatch):
    import data_provider.base as base

    monkeypatch.setattr(ndl, "_LIVE_ACTUAL_MIN_INTERVAL_SECONDS", 0.0)
    monkeypatch.setattr(base, "DataFetcherManager", _fake_manager(_Quote()))

    assert ndl._fetch_live_actual("002805") == _QUOTE


def test_fetch_live_actual_rejects_inconsistent_quote(monkeypatch):
    """高/低点必须包住开收盘，快照脏数据不许进台账。"""
    import data_provider.base as base

    monkeypatch.setattr(ndl, "_LIVE_ACTUAL_MIN_INTERVAL_SECONDS", 0.0)
    monkeypatch.setattr(base, "DataFetcherManager", _fake_manager(_Quote(high=10.1, price=12.0)))

    assert ndl._fetch_live_actual("002805") is None


def test_fetch_live_actual_rejects_partial_quote(monkeypatch):
    import data_provider.base as base

    monkeypatch.setattr(ndl, "_LIVE_ACTUAL_MIN_INTERVAL_SECONDS", 0.0)
    monkeypatch.setattr(base, "DataFetcherManager", _fake_manager(_Quote(low=None)))

    assert ndl._fetch_live_actual("002805") is None


def test_is_latest_closed_session_follows_the_trading_calendar(monkeypatch):
    from src.core import trading_calendar as cal

    monkeypatch.setattr(cal, "get_market_for_stock", lambda code: "cn")
    monkeypatch.setattr(cal, "get_effective_trading_date", lambda market, *a, **k: date(2026, 10, 12))

    assert ndl._is_latest_closed_session("002805", "2026-10-12") is True
    assert ndl._is_latest_closed_session("002805", "2026-10-09") is False


def test_verify_one_backfills_once_and_stays_idempotent(tmp_path, monkeypatch):
    _seed_ledger(tmp_path / "ledger.db", monkeypatch)
    monkeypatch.setattr(ndl, "_load_actual_from_warehouse", lambda code, day: None)
    monkeypatch.setattr(ndl, "_is_latest_closed_session", lambda code, day: True)
    monkeypatch.setattr(ndl, "_live_quote_session_day", lambda code: _TODAY)
    monkeypatch.setattr(ndl, "_fetch_live_actual", lambda code: dict(_QUOTE))

    assert ndl.verify_one("002805", _TODAY) is True
    row = _row(tmp_path / "ledger.db")
    assert row["actual_open"] == 19.25
    assert row["actual_high"] == 21.38
    assert row["actual_low"] == 18.83
    assert row["actual_close"] == 18.86
    assert row["dev_close_pct"] == round((20.71 - 18.86) / 18.86 * 100.0, 3)
    assert row["max_dev_field"]
    assert row["grade"]

    # 二次执行不再改写已核对的历史（哪怕上游快照换了值）
    monkeypatch.setattr(ndl, "_fetch_live_actual", lambda code: {"open": 1.0, "high": 9.0, "low": 1.0, "close": 9.0})
    ndl._live_actual_cache.clear()
    assert ndl.verify_one("002805", _TODAY) is False
    assert _row(tmp_path / "ledger.db")["actual_close"] == 18.86


def test_verify_one_uses_canonical_code(tmp_path, monkeypatch):
    _seed_ledger(tmp_path / "ledger.db", monkeypatch)
    monkeypatch.setattr(ndl, "_load_actual", lambda code, day: dict(_QUOTE))

    assert ndl.verify_one("002805.SZ", _TODAY) is True
    assert _row(tmp_path / "ledger.db")["actual_close"] == 18.86


def test_record_forecast_backfills_the_anchor_day_row(tmp_path, monkeypatch):
    """「12 号收盘后出了 13 号预测」的那一刻，顺手把 12 号那条补全。"""
    db = tmp_path / "ledger.db"
    _seed_ledger(db, monkeypatch, target=_TODAY, as_of=_PREV)
    monkeypatch.setattr(ndl, "_load_actual_from_warehouse", lambda code, day: None)
    monkeypatch.setattr(ndl, "_is_latest_closed_session", lambda code, day: True)
    monkeypatch.setattr(ndl, "_live_quote_session_day", lambda code: _TODAY)
    monkeypatch.setattr(ndl, "_fetch_live_actual", lambda code: dict(_QUOTE))

    assert ndl.record_forecast(
        stock_code="002805",
        stock_name="丰元股份",
        as_of_date=_TODAY,
        target_date=_NEXT,
        summary={"last_close": 18.86, "next_day_open": 19.1, "next_day_high": 20.2,
                 "next_day_low": 18.7, "next_day_close": 19.3},
        market="cn",
        engine_tier="kronos",
    )

    assert _row(db, target=_TODAY)["actual_close"] == 18.86
    assert _row(db, target=_NEXT)["actual_close"] is None


def test_record_forecast_skips_backfill_when_disabled(tmp_path, monkeypatch):
    db = tmp_path / "ledger.db"
    _seed_ledger(db, monkeypatch, target=_TODAY, as_of=_PREV)
    monkeypatch.setattr(ndl, "_VERIFY_ON_RECORD", False)

    assert ndl.record_forecast(
        stock_code="002805",
        stock_name="丰元股份",
        as_of_date=_TODAY,
        target_date=_NEXT,
        summary={"last_close": 18.86, "next_day_close": 19.3},
        market="cn",
    )
    assert _row(db, target=_TODAY)["actual_close"] is None


def test_cli_verify_default_limit_is_not_zero(tmp_path, monkeypatch):
    """`--limit` 缺省是 0（对 list 表示不限），verify 不能因此变成 SQL ``LIMIT 0`` 而静默 0 条。"""
    import sys

    db = tmp_path / "ledger.db"
    _seed_ledger(db, monkeypatch)
    monkeypatch.setattr(ndl, "_load_actual", lambda code, day: dict(_QUOTE))
    monkeypatch.setattr(sys, "argv", ["next_day_ledger", "verify"])

    assert ndl._main() == 0
    assert _row(db)["actual_close"] == 18.86
