# -*- coding: utf-8 -*-
"""预测偏差校验与二次推演的核心口径测试（全部离线，不触网）。"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from src.services import prediction_deviation_guard as guard

CN = ZoneInfo("Asia/Shanghai")


def _prediction(**overrides):
    base = {
        "stock_code": "600519",
        "stock_name": "测试标的",
        "prev_close": 10.0,
        "open": 10.2,
        "high": 10.45,
        "low": 10.0,
        "close": 10.3,
    }
    base.update(overrides)
    return base


def test_trigger_window_only_after_25_minutes(monkeypatch):
    monkeypatch.delenv("PREDICTION_DEVIATION_GUARD_TRIGGER_MINUTE", raising=False)
    monkeypatch.delenv("PREDICTION_DEVIATION_GUARD_TIME", raising=False)
    assert guard.in_trigger_window(datetime(2026, 11, 3, 9, 54, tzinfo=CN)) is False
    assert guard.in_trigger_window(datetime(2026, 11, 3, 9, 55, tzinfo=CN)) is True
    assert guard.in_trigger_window(datetime(2026, 11, 3, 14, 50, tzinfo=CN)) is True
    assert guard.in_trigger_window(datetime(2026, 11, 3, 14, 51, tzinfo=CN)) is False


def test_trigger_time_prefers_hhmm_config(monkeypatch):
    """固定每日任务与校验窗口必须共用同一口径，避免任务 09:55 跑、窗口却在 10:05 开。"""
    monkeypatch.delenv("PREDICTION_DEVIATION_GUARD_TRIGGER_MINUTE", raising=False)
    monkeypatch.setenv("PREDICTION_DEVIATION_GUARD_TIME", "10:05")
    assert guard.trigger_time_label() == "10:05"
    assert guard._trigger_minute() == 10 * 60 + 5
    assert guard.in_trigger_window(datetime(2026, 11, 3, 10, 4, tzinfo=CN)) is False
    assert guard.in_trigger_window(datetime(2026, 11, 3, 10, 5, tzinfo=CN)) is True


def test_trigger_time_falls_back_to_legacy_offset(monkeypatch):
    monkeypatch.delenv("PREDICTION_DEVIATION_GUARD_TIME", raising=False)
    monkeypatch.setenv("PREDICTION_DEVIATION_GUARD_TRIGGER_MINUTE", "40")
    assert guard.trigger_time_label() == "10:10"


def test_trigger_time_invalid_config_falls_back(monkeypatch):
    monkeypatch.delenv("PREDICTION_DEVIATION_GUARD_TRIGGER_MINUTE", raising=False)
    monkeypatch.setenv("PREDICTION_DEVIATION_GUARD_TIME", "25:99")
    assert guard.trigger_time_label() == "09:55"


def test_run_if_due_returns_already_running_when_locked():
    """固定任务与 60s 轮询并发时，后到的一轮必须直接放弃，不能重复推送。"""
    assert guard._RUN_LOCK.acquire(blocking=False)
    try:
        result = guard.run_if_due(notify=False)
    finally:
        guard._RUN_LOCK.release()
    assert result["skipped_reason"] == "already_running"


def test_run_if_due_skips_when_already_ran_today(monkeypatch):
    monkeypatch.setattr(guard, "_LAST_RUN_DATE", "2026-11-03")
    monkeypatch.setattr("src.core.trading_calendar.is_market_open", lambda market, day: True)
    result = guard.run_if_due(now=datetime(2026, 11, 3, 10, 0, tzinfo=CN))
    assert result["skipped_reason"] == "already_ran_today"


def test_evaluate_deviation_normal_case_not_triggered():
    live = {
        "stock_code": "600519",
        "open": 10.15, "high": 10.28, "low": 10.05,
        "price": 10.18, "prev_close": 10.0, "change_pct": 1.8,
    }
    result = guard.evaluate_deviation(_prediction(), live)
    assert result["triggered"] is False
    assert result["severity"] == "normal"
    assert result["reasons"] == []


def test_evaluate_deviation_uses_live_trade_date_and_stock_name(monkeypatch):
    calls = []

    def _limits(code, prev_close, as_of=None, name=None):
        calls.append((code, prev_close, as_of, name))
        return None, None

    monkeypatch.setattr("src.core.price_limit.limit_prices", _limits)
    prediction = _prediction(target_date="2026-10-30")
    live = {
        "stock_code": "600519",
        "stock_name": "行情名称",
        "trade_date": "2026-10-29",
        "open": 10.2,
        "high": 10.45,
        "low": 10.0,
        "price": 10.3,
        "prev_close": 10.0,
    }

    guard.evaluate_deviation(prediction, live)

    assert calls == [("600519", 10.0, "2026-10-29", "测试标的")]


def test_prior_limit_down_count_uses_each_ledger_target_date(monkeypatch):
    calls = []
    rows = [{
        "target_date": "2026-10-29",
        "anchor_close": 10.0,
        "actual_close": 9.0,
        "stock_name": "测试标的",
    }]

    monkeypatch.setattr("src.services.kronos.next_day_ledger.list_recent", lambda **kwargs: rows)

    def _limits(code, prev_close, as_of=None, name=None):
        calls.append((code, prev_close, as_of, name))
        return 10.0, 9.0

    monkeypatch.setattr("src.core.price_limit.limit_prices", _limits)

    assert guard._prior_limit_down_days("600519", "2026-10-30") == 1
    assert calls == [("600519", 10.0, "2026-10-29", "测试标的")]


def test_evaluate_deviation_limit_down_mismatch_is_critical():
    """典型场景：前一日跌停后建仓，次日预测给反弹，实际再次跌停。"""
    live = {
        "stock_code": "600519",
        "open": 9.5, "high": 9.6, "low": 9.0,
        "price": 9.0, "prev_close": 10.0, "change_pct": -10.0,
    }
    result = guard.evaluate_deviation(_prediction(), live, prior_limit_down_days=1)
    assert result["triggered"] is True
    assert result["severity"] == "critical"
    assert result["flags"]["limit_down_hit"] is True
    assert result["flags"]["direction_reversed"] is True
    assert result["flags"]["prior_limit_down_days"] == 1
    assert any("跌停" in reason for reason in result["reasons"])
    assert result["deviations"]["close"] < -10


def test_evaluate_deviation_open_and_close_thresholds_are_configurable(monkeypatch):
    monkeypatch.setenv("PREDICTION_DEVIATION_GUARD_OPEN_PCT", "0.2")
    monkeypatch.setenv("PREDICTION_DEVIATION_GUARD_CLOSE_PCT", "0.2")
    live = {
        "stock_code": "600519",
        "open": 10.5, "high": 10.55, "low": 10.2,
        "price": 10.52, "prev_close": 10.0,
    }
    result = guard.evaluate_deviation(_prediction(), live)
    assert result["triggered"] is True
    assert result["severity"] in ("warn", "critical")


def test_secondary_forecast_covers_remaining_session_and_respects_limits():
    now = datetime(2026, 11, 3, 10, 0, tzinfo=CN)
    live = {
        "stock_code": "600519",
        "trade_date": "2026-11-03",
        "open": 9.5, "high": 9.6, "low": 9.0,
        "price": 9.05, "prev_close": 10.0,
        "change_pct": -9.5, "volume_ratio": 2.1,
        "volume": 10_000_000, "amount": 100_000_000,
    }
    capital_flow = {
        "status": "ok",
        "data": {"stock_flow": {"main_net_inflow_ratio": -8.0, "main_net_inflow": -8_000_000}},
    }
    forecast = guard.build_secondary_forecast(
        stock_code="600519", prediction=_prediction(), live=live,
        now=now, capital_flow=capital_flow,
    )
    assert forecast["progress"] == pytest.approx(0.125)
    assert forecast["volume_factor"] == pytest.approx(1.15)
    assert forecast["flow_bias_pct"] < 0
    assert forecast["capital_flow"]["status"] == "ok"

    high, low, close = forecast["high"], forecast["low"], forecast["close"]
    assert high >= max(forecast["open"], close, 9.05)
    assert low <= min(forecast["open"], close, 9.05)
    # 跌停物理边界 9.00
    assert low >= 9.0
    assert close >= 9.0

    # 覆盖至收盘：10:30 ~ 15:00 的剩余检查点
    times = [point["time"] for point in forecast["remaining"]]
    assert times[0] == "10:30"
    assert times[-1] == "15:00"
    assert {"11:30", "13:30", "14:30"} <= set(times)
    prev_close = forecast["remaining"][0]["open"]
    for point in forecast["remaining"]:
        assert point["high"] >= max(point["open"], point["close"])
        assert point["low"] <= min(point["open"], point["close"])
        assert point["open"] == prev_close
        prev_close = point["close"]


def test_secondary_forecast_without_live_price_returns_empty_series():
    live = {"stock_code": "600519", "trade_date": "2026-11-03", "prev_close": 10.0}
    out = guard.build_secondary_forecast(
        stock_code="600519", prediction=_prediction(), live=live,
        now=datetime(2026, 11, 3, 9, 55, tzinfo=CN),
    )
    assert out["remaining"] == []
    assert out["close"] is None


def test_fetch_quote_normalizes_unified_fields(monkeypatch):
    """上游 unified quote 用 open_price/pre_close，必须归一成本模块的 open/prev_close。

    不做这一步时，开盘偏差、方向反向、跌停错配三项在真实链路里读到的都是 None，
    永远不会触发（单测曾用 open/prev_close 造假输入，把问题掩盖住了）。
    """

    class _FakeQuote:
        def __init__(self, data):
            self._data = data

        def to_dict(self):
            return dict(self._data)

    class _FakeFetcher:
        def get_realtime_quote(self, code):
            return _FakeQuote({
                "code": code, "price": 1480.0, "open_price": 1450.0,
                "high": 1480.0, "low": 1435.1, "pre_close": 1439.1,
                "change_pct": 2.84, "volume_ratio": 1.41,
            })

    monkeypatch.setattr(
        "src.services.kline_service.market_phase_snapshot",
        lambda code: {"market_phase": "intraday", "trade_date": "2026-11-03",
                      "is_trading": True},
    )

    live = guard._fetch_quote(_FakeFetcher(), "600519")
    assert live["open"] == 1450.0
    assert live["prev_close"] == 1439.1
    assert live["trade_date"] == "2026-11-03"
    assert live["market_phase"] == "intraday"


def test_alert_persistence_is_idempotent_and_upgrades(tmp_path, monkeypatch):
    db = tmp_path / "guard.db"
    monkeypatch.setenv("PREDICTION_DEVIATION_GUARD_DB", str(db))

    live = {"stock_code": "600519", "open": 10.4, "high": 10.6, "low": 10.3, "price": 10.55,
            "prev_close": 10.0}
    evaluation = guard.evaluate_deviation(_prediction(), live)
    assert evaluation["triggered"] is True

    first = guard.record_alert(
        trade_date="2026-11-03", stock_code="600519", stock_name="测试标的",
        checked_at="2026-11-03T09:55:00+08:00", evaluation=evaluation, secondary=None,
    )
    assert first is True
    repeated = guard.record_alert(
        trade_date="2026-11-03", stock_code="600519", stock_name="测试标的",
        checked_at="2026-11-03T09:56:00+08:00", evaluation=evaluation, secondary=None,
    )
    assert repeated is False

    items = guard.recent_alerts(trade_date="2026-11-03", limit=10)
    assert len(items) == 1
    assert items[0]["stock_code"] == "600519"
    assert items[0]["severity"] == evaluation["severity"]


def test_resolve_codes_prefers_user_t0_watchlist(monkeypatch):
    """登录用户应自动取各自 T+0 实时监控矩阵，且只认 watch 层级。"""
    monkeypatch.delenv("PREDICTION_DEVIATION_GUARD_CODES", raising=False)
    monkeypatch.delenv("INTRADAY_WATCH_CODES", raising=False)
    monkeypatch.setattr(guard, "_scope_user_id", lambda: 7)

    class _FakeWatchlist:
        def list_all(self, user_id):
            assert user_id == 7
            return [
                {"symbol": "600519", "level": "watch"},
                {"symbol": "000001", "level": "watch"},
                {"symbol": "300750", "level": "special"},
            ]

    monkeypatch.setattr(
        "src.stock_platform.user_watchlist.PlatformUserWatchlistService", _FakeWatchlist)

    assert guard._resolve_codes(max_codes=2) == ["600519", "000001"]


def test_alerts_are_isolated_per_user_and_filter_by_codes(tmp_path, monkeypatch):
    monkeypatch.setenv("PREDICTION_DEVIATION_GUARD_DB", str(tmp_path / "guard.db"))
    live = {"stock_code": "600519", "open": 10.4, "high": 10.6, "low": 10.3,
            "price": 10.55, "prev_close": 10.0}
    evaluation = guard.evaluate_deviation(_prediction(), live)

    guard.record_alert(
        trade_date="2026-11-03", stock_code="600519", stock_name="测试标的",
        checked_at="2026-11-03T09:55:00+08:00", evaluation=evaluation, secondary=None, user_id=1)
    guard.record_alert(
        trade_date="2026-11-03", stock_code="000001", stock_name="测试标的2",
        checked_at="2026-11-03T09:55:00+08:00", evaluation=evaluation, secondary=None, user_id=1)
    guard.record_alert(
        trade_date="2026-11-03", stock_code="600519", stock_name="测试标的",
        checked_at="2026-11-03T09:55:00+08:00", evaluation=evaluation, secondary=None, user_id=2)

    items = guard.recent_alerts(
        trade_date="2026-11-03", limit=10, user_id=1, codes=["600519"])
    assert [item["stock_code"] for item in items] == ["600519"]
    assert all(item["user_id"] == 1 for item in items)
    # 空监控矩阵不应回退成“全部告警”
    assert guard.recent_alerts(trade_date="2026-11-03", limit=10, user_id=1, codes=[]) == []


def test_legacy_alert_table_is_migrated_to_user_scope(tmp_path, monkeypatch):
    """存量库只有 (trade_date, stock_code) 唯一键时，必须在建索引前完成重建迁移。"""
    import sqlite3

    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE deviation_alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trade_date TEXT NOT NULL,
            stock_code TEXT NOT NULL,
            stock_name TEXT,
            checked_at TEXT NOT NULL,
            severity TEXT NOT NULL,
            trigger_reasons TEXT,
            predicted_json TEXT,
            actual_json TEXT,
            deviations_json TEXT,
            context_json TEXT,
            secondary_json TEXT,
            notified INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            UNIQUE(trade_date, stock_code)
        );
        CREATE INDEX idx_pdg_date ON deviation_alerts(trade_date, severity);
        """
    )
    conn.execute(
        "INSERT INTO deviation_alerts "
        "(trade_date, stock_code, checked_at, severity, created_at) "
        "VALUES ('2026-11-03', '600519', 'x', 'warn', 'x')"
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("PREDICTION_DEVIATION_GUARD_DB", str(db_path))
    monkeypatch.setattr(guard, "_schema_ready_paths", set())

    opened = guard._connect()
    try:
        columns = {row[1] for row in opened.execute("PRAGMA table_info(deviation_alerts)")}
        indexes = {row[1] for row in opened.execute("PRAGMA index_list(deviation_alerts)")}
        migrated = opened.execute(
            "SELECT user_id FROM deviation_alerts WHERE stock_code = '600519'").fetchall()
    finally:
        opened.close()

    assert "user_id" in columns
    assert "idx_pdg_user_date" in indexes
    # 存量告警归属全局（user_id=0），不丢数据
    assert [int(row[0]) for row in migrated] == [0]
    assert len(guard.recent_alerts(trade_date="2026-11-03", limit=10, user_id=0)) == 1


def test_run_if_due_checks_each_active_user_scope(tmp_path, monkeypatch):
    """后台调度需要遍历活跃用户，逐户绑定数据域，使用各自的 T+0 监控矩阵。"""
    monkeypatch.setenv("PREDICTION_DEVIATION_GUARD_DB", str(tmp_path / "guard.db"))
    monkeypatch.setenv("PREDICTION_DEVIATION_GUARD_ENABLED", "true")
    monkeypatch.setattr("src.core.trading_calendar.is_market_open", lambda market, day: True)
    monkeypatch.setattr(guard, "_LAST_RUN_DATE", None)
    monkeypatch.setattr(guard, "_meta_get", lambda key: None)
    monkeypatch.setattr(guard, "_meta_set", lambda key, value: None)
    monkeypatch.setattr(guard, "_active_platform_user_ids", lambda: [1, 2])

    seen = []

    def _fake_run_guard(codes=None, *, now=None, notify=True, force=False):
        seen.append(guard._scope_user_id())
        return {
            "user_id": guard._scope_user_id(), "codes_checked": 2, "alerts": 0,
            "critical": 0, "warn": 0, "skipped": 0, "items": [], "skipped_items": [],
            "notified": False, "triggered": False,
        }

    monkeypatch.setattr(guard, "run_guard", _fake_run_guard)

    result = guard.run_if_due(notify=False, now=datetime(2026, 11, 3, 10, 0, tzinfo=CN))
    assert seen == [1, 2]
    assert result["user_count"] == 2
    assert result["codes_checked"] == 4

def test_entry_block_only_blocks_critical(monkeypatch):
    """开仓闸门：只有 critical 阻断；warn 仍放行；无告警返回 (False, None)。"""
    monkeypatch.setattr(guard, "active_alert_for", lambda code, now=None: {
        "severity": "warn", "trigger_reasons": ["open_dev"],
    })
    blocked, alert = guard.entry_block("600000")
    assert blocked is False and alert["severity"] == "warn"

    monkeypatch.setattr(guard, "active_alert_for", lambda code, now=None: {
        "severity": "critical", "trigger_reasons": ["low_dev", "close_dev"],
    })
    blocked, alert = guard.entry_block("600000")
    assert blocked is True
    assert alert["trigger_reasons"] == ["low_dev", "close_dev"]

    monkeypatch.setattr(guard, "active_alert_for", lambda code, now=None: None)
    assert guard.entry_block("600000") == (False, None)
