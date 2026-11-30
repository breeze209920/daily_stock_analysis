# -*- coding: utf-8 -*-
"""下一交易日台账：四价分字段精准率口径测试。"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from src.services.kronos import next_day_ledger as ndl

#: 台账写入守卫按 Asia/Shanghai 的写入日判断，测试也必须用同一时区取当日，
#: 否则在 UTC runner 跨日界时会被「target_date < 写入日」误拒。
_SHANGHAI = ZoneInfo("Asia/Shanghai")


def _market_today() -> str:
    return datetime.now(_SHANGHAI).date().isoformat()


def test_should_retain_next_day_forecast_default_and_force():
    """默认只留「非交易时段 + 无盘中降级」的正式预测；force 是显式补跑开关。"""
    from src.services.kronos.service import (
        _anchor_is_unfinished_today,
        _should_retain_next_day_forecast,
    )

    # 正式留存：收盘后、无降级
    assert _should_retain_next_day_forecast(intraday_degraded=False, session_in_progress=False)
    # 盘中 / 降级：默认不写（原设计：锚点会随价移动，且会挡住收盘后的正式行）
    assert not _should_retain_next_day_forecast(intraday_degraded=False, session_in_progress=True)
    assert not _should_retain_next_day_forecast(intraday_degraded=True, session_in_progress=False)
    # 显式补跑：允许写
    assert _should_retain_next_day_forecast(
        intraday_degraded=True, session_in_progress=True, force=True
    )

    # 锚点是「今天且未收盘」→ 不留存（2026-10-12 午休那 6 只就是这样进来的）
    assert not _should_retain_next_day_forecast(
        intraday_degraded=False,
        session_in_progress=False,
        anchor_is_unfinished_today=True,
    )
    # force 仍然可以强行写
    assert _should_retain_next_day_forecast(
        intraday_degraded=False,
        session_in_progress=False,
        anchor_is_unfinished_today=True,
        force=True,
    )

    import datetime as _dt

    from src.core.trading_calendar import MarketPhase

    today = _dt.date(2026, 10, 12)
    now = _dt.datetime(2026, 10, 12, 11, 37)
    # 交易日历可用时按 phase 判断
    assert _anchor_is_unfinished_today(today, now, "cn", MarketPhase.LUNCH_BREAK)
    assert not _anchor_is_unfinished_today(today, now, "cn", MarketPhase.POSTMARKET)
    # 锚点不是今天（例如周五收盘锚点）→ 与是否盘中无关
    assert not _anchor_is_unfinished_today(_dt.date(2026, 10, 9), now, "cn", MarketPhase.LUNCH_BREAK)
    # 拿不到日历 → 按当地收盘小时兜底：11:37 未收盘、19:10 已收盘
    assert _anchor_is_unfinished_today(today, now, "cn", None)
    assert not _anchor_is_unfinished_today(today, _dt.datetime(2026, 10, 12, 19, 10), "cn", None)


def test_market_retention_skips_existing_and_tags_engine_tier(tmp_path, monkeypatch):
    """全盘留存：已存在的目标日跳过，写进去的行带 engine_tier，便于按来源回测。"""
    import sys
    import types

    from src.core.trading_calendar import is_market_open, nth_trading_day

    # 动态构造自洽的历史交易日：(锚点, 次一交易日)；写死日期会随日历推进腐烂
    cursor = datetime.now(_SHANGHAI).date()
    while True:
        cursor -= timedelta(days=1)
        if is_market_open("cn", cursor):
            break
    as_of = cursor.isoformat()
    target = nth_trading_day("cn", cursor, 2).isoformat()

    ledger_path = tmp_path / "ledger.db"
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(ledger_path))
    monkeypatch.setenv("FORECAST_ENGINE_MODE", "engine")
    monkeypatch.setattr(ndl, "_market_codes", lambda **_: ["600048", "000001", "300750"])
    monkeypatch.setattr(ndl, "_market_of", lambda code: "cn")

    def fake_forecast(code: str):
        return {
            "success": True,
            "stock_code": code,
            "stock_name": code,
            "engine_tier": "engine",
            "model_type": "engine-v3",
            # 锚点用过去的交易日：盘中跑测试时不会被「锚点未收盘」守卫拦下
            "as_of_date": as_of,
            "next_trading_date": target,
            "summary": {
                "last_close": 10.0,
                "next_day_open": 10.1,
                "next_day_high": 10.2,
                "next_day_low": 9.9,
                "next_day_close": 10.05,
                "next_day_confidence": 50.0,
            },
        }

    module = types.ModuleType("src.services.kronos.deterministic")
    module.deterministic_forecast = fake_forecast
    monkeypatch.setitem(sys.modules, "src.services.kronos.deterministic", module)

    first = ndl.run_market_retention(progress_every=0, now=target)
    assert first["success"] and first["written"] == 3 and first["skipped"] == 0

    rows = ndl.list_recent(days=30, limit=50)
    assert {r["stock_code"] for r in rows} == {"600048", "000001", "300750"}
    assert all(r["engine_tier"] == "engine" for r in rows)
    assert all(r["target_date"] == target for r in rows)

    # 再跑一遍：同标的同目标日已存在 → 全部跳过，不覆盖
    second = ndl.run_market_retention(progress_every=0, now=target)
    assert second["written"] == 0 and second["skipped"] == 3


def test_market_retention_skips_unfinished_anchor(tmp_path, monkeypatch):
    """盘中手动跑全盘时，锚点未收盘的行不许写入（与预测主链路同一守卫）。"""
    import sys
    import types

    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "ledger2.db"))
    monkeypatch.setenv("FORECAST_ENGINE_MODE", "engine")
    monkeypatch.setattr(ndl, "_market_codes", lambda **_: ["600048"])
    monkeypatch.setattr(ndl, "_anchor_is_unfinished", lambda anchor_day, market="cn": True)

    module = types.ModuleType("src.services.kronos.deterministic")
    module.deterministic_forecast = lambda code: {
        "success": True,
        "stock_name": code,
        "engine_tier": "engine",
        "as_of_date": "2026-10-12",
        "next_trading_date": "2026-10-13",
        "summary": {"last_close": 10.0, "next_day_close": 10.1},
    }
    monkeypatch.setitem(sys.modules, "src.services.kronos.deterministic", module)

    out = ndl.run_market_retention(progress_every=0)
    assert out["written"] == 0
    assert out["skipped_unfinished_anchor"] == 1
    assert ndl.list_recent(days=7, limit=10) == []


def test_anchor_is_unfinished_uses_calendar_phase(monkeypatch):
    """`_anchor_is_unfinished` 走交易日历的时段判定；锚点不是今天就一律放行。"""
    import datetime as _dt

    from src.core import trading_calendar as cal

    monkeypatch.setattr(cal, "get_market_now", lambda market: _dt.datetime(2026, 10, 12, 11, 37))
    monkeypatch.setattr(cal, "infer_market_phase", lambda market, now: "lunch_break")
    assert ndl._anchor_is_unfinished("2026-10-12", "cn") is True
    assert ndl._anchor_is_unfinished("2026-10-09", "cn") is False

    monkeypatch.setattr(cal, "infer_market_phase", lambda market, now: cal.MarketPhase.POSTMARKET)
    assert ndl._anchor_is_unfinished("2026-10-12", "cn") is False


from src.services.quant import next_day_fusion_ledger as fusion_ledger


def _insert_row(conn: sqlite3.Connection, **kw) -> None:
    cols = ", ".join(kw)
    marks = ", ".join("?" for _ in kw)
    conn.execute(f"INSERT INTO next_day_forecasts ({cols}) VALUES ({marks})", tuple(kw.values()))


def _seed(db_path, monkeypatch) -> None:
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(db_path))
    conn = ndl._connect()
    try:
        today = _market_today()
        common = {
            "as_of_date": today,
            "target_date": today,
            "predicted_at": today + "T17:00:00",
            "shrink_k": 1.0,
            "confidence": 50.0,
            "raw_open": None,
            "raw_high": None,
            "raw_low": None,
            "raw_close": None,
            "range_low": None,
            "range_high": None,
            "range_risk": None,
            "verified_at": today + "T18:40:00",
            "created_at": today + "T17:00:00",
        }
        _insert_row(
            conn,
            stock_code="600001",
            stock_name="A",
            market="main",
            anchor_close=10.0,
            pred_open=10.05, pred_high=10.80, pred_low=9.50, pred_close=10.20,
            actual_open=10.00, actual_high=10.50, actual_low=9.70, actual_close=10.10,
            **common,
        )
        _insert_row(
            conn,
            stock_code="300001",
            stock_name="B",
            market="growth",
            anchor_close=20.0,
            pred_open=20.10, pred_high=20.30, pred_low=19.60, pred_close=19.80,
            actual_open=20.00, actual_high=20.50, actual_low=19.80, actual_close=19.90,
            **common,
        )
        conn.commit()
    finally:
        conn.close()


def test_field_stats_per_price(tmp_path, monkeypatch):
    _seed(tmp_path / "ledger.db", monkeypatch)

    result = ndl.stats(days=7)

    assert result["verified"] == 2
    fields = result["fields"]

    assert fields["open"]["n"] == 2
    assert fields["open"]["hit_1pct"] == 100.0

    assert fields["high"]["n"] == 2
    assert fields["high"]["hit_1pct"] == 50.0
    assert fields["high"]["containment_pct"] == 50.0

    assert fields["low"]["hit_1pct"] == 0.0
    assert fields["low"]["hit_25pct"] == 100.0
    assert fields["low"]["containment_pct"] == 100.0

    assert fields["close"]["hit_1pct"] == 100.0
    assert fields["close"]["direction_hit_rate_pct"] == 100.0

    band = fields["band"]
    assert band["n"] == 2
    assert band["pred_width_mean_pct"] == 8.25
    assert band["actual_width_mean_pct"] == 5.75
    assert band["both_contained_pct"] == 50.0

    assert set(result["by_market"]) == {"main", "growth"}


def test_field_stats_empty_ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "empty.db"))

    result = ndl.stats(days=7)

    assert result["verified"] == 0
    assert set(result["fields"]) >= {"open", "high", "low", "close"}
    assert result["fields"]["open"]["n"] == 0
    assert result["field_thresholds_pct"]["hit_1pct"] == 1.0


def test_schema_migration_adds_attribution_columns(tmp_path, monkeypatch):
    db = tmp_path / "old.db"
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(db))
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE next_day_forecasts ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, stock_code TEXT NOT NULL, "
        "target_date TEXT NOT NULL, as_of_date TEXT NOT NULL, predicted_at TEXT NOT NULL, "
        "anchor_close REAL NOT NULL, shrink_k REAL NOT NULL, created_at TEXT NOT NULL, "
        "UNIQUE(stock_code, target_date))"
    )
    conn.commit()
    conn.close()

    upgraded = ndl._connect()
    cols = {row[1] for row in upgraded.execute("PRAGMA table_info(next_day_forecasts)")}
    upgraded.close()

    for name in (
        "model_raw_open", "model_raw_high", "model_raw_low", "model_raw_close",
        "model_raw_physical_invalid", "model_raw_limit_clipped",
        "model_raw_gap_pct", "model_raw_amplitude_pct",
        "model_raw_first_bar_dispersion_pct",
        "consensus_score", "path_calibration_factor", "regime",
        "unavailable_reason",
    ):
        assert name in cols


def test_record_forecast_stores_attribution(tmp_path, monkeypatch):
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "ledger.db"))
    summary = {
        "last_close": 10.0,
        "next_day_open": 10.0, "next_day_high": 10.5, "next_day_low": 9.8, "next_day_close": 10.1,
        "next_day_raw_open": 10.2, "next_day_raw_high": 10.5, "next_day_raw_low": 9.8, "next_day_raw_close": 10.2,
        "next_day_model_raw_open": 10.4, "next_day_model_raw_high": 10.6,
        "next_day_model_raw_low": 9.7, "next_day_model_raw_close": 10.5,
        "next_day_model_raw_physical_invalid": False,
        "next_day_model_raw_limit_clipped": True,
        "next_day_model_raw_gap_pct": 4.0,
        "next_day_model_raw_amplitude_pct": 9.0,
        "next_day_model_raw_first_bar_dispersion_pct": 4.8,
        "next_day_confidence": 55.0,
        "next_day_consensus_score": 0.0,
        "path_calibration_factor": 0.55,
        "next_day_regime": {
            "board": "main", "limit_up_count": 1, "is_limit_up": True, "vol_bucket": "high",
        },
    }

    assert ndl.record_forecast(
        stock_code="600001", stock_name="A",
        as_of_date=_market_today(), target_date=_market_today(),
        summary=summary, market="cn",
    )

    row = ndl.list_recent(days=7, code="600001")[0]
    assert row["model_raw_close"] == 10.5
    assert row["model_raw_physical_invalid"] == 0
    assert row["model_raw_limit_clipped"] == 1
    assert row["model_raw_gap_pct"] == 4.0
    assert row["model_raw_amplitude_pct"] == 9.0
    assert row["model_raw_first_bar_dispersion_pct"] == 4.8
    assert row["consensus_score"] == 0.0
    assert row["path_calibration_factor"] == 0.55
    assert "limit_up_count" in (row["regime"] or "")


def test_list_recent_attaches_display_four_prices_from_fusion_ledger(tmp_path, monkeypatch):
    """留存行要带上「展示口径」四价（融合后），否则历史视图与卡片同一天两个数。"""
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("KRONOS_NEXT_DAY_FUSION_LEDGER_PATH", str(tmp_path / "fusion.db"))
    today = _market_today()
    summary = {
        "last_close": 10.0,
        "next_day_open": 10.1, "next_day_high": 10.5, "next_day_low": 9.8, "next_day_close": 10.2,
    }
    assert ndl.record_forecast(
        stock_code="600001", stock_name="A",
        as_of_date=today, target_date=today, summary=summary, market="cn",
    )
    assert fusion_ledger.record_fusion(
        stock_code="600001", stock_name="A",
        prediction={
            "as_of_date": today, "target_date": today,
            "open": 10.15, "high": 10.6, "low": 9.75, "close": 10.35,
            "fusion": {"combined_support": 0.1, "adjust_pct": 0.12, "atr_pct": 1.0},
        },
    )

    row = ndl.list_recent(days=7, code="600001")[0]
    assert row["display_source"] == "fusion"
    assert row["display_close"] == 10.35
    assert row["pred_close"] == 10.2  # 收缩后口径仍保留，供三线对照


def test_list_recent_without_fusion_row_leaves_display_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("KRONOS_NEXT_DAY_FUSION_LEDGER_PATH", str(tmp_path / "fusion.db"))
    today = _market_today()
    assert ndl.record_forecast(
        stock_code="600002", stock_name="B",
        as_of_date=today, target_date=today,
        summary={"last_close": 10.0, "next_day_open": 10.0, "next_day_high": 10.3,
                 "next_day_low": 9.9, "next_day_close": 10.1},
        market="cn",
    )
    row = ndl.list_recent(days=7, code="600002")[0]
    assert row["display_close"] is None
    assert row["display_source"] is None


def _insert_pending(db_path, monkeypatch, *, code: str, target: str, as_of: str) -> None:
    """插一条「待核对」留存行（无实际值），用于停牌判定用例。"""
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(db_path))
    conn = ndl._connect()
    try:
        conn.execute(
            "INSERT INTO next_day_forecasts (stock_code, stock_name, as_of_date, target_date, "
            "predicted_at, market, anchor_close, shrink_k, pred_close, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (code, code, as_of, target, as_of + "T17:00:00", "cn", 10.0, 1.0, 10.2, as_of + "T17:00:00"),
        )
        conn.commit()
    finally:
        conn.close()


def test_mark_unavailable_flags_suspended_and_heals_when_bar_returns(tmp_path, monkeypatch):
    """停牌股：全市场已有该日 bar、唯独它没有 → 标记为不可核对；仓库补上后自愈。

    停牌股永远不会有实际四价，旧口径下它长期占着「待核对」，既让计数归不了零，
    又让每个交易日的核对都白跑一遍仓库与行情快照（实例：600825 新华传媒 10-13 起停牌）。
    """
    db = tmp_path / "ledger.db"
    # 固定台账窗口基准日，避免固定夹具随真实日期滑出 30 天保留窗口
    monkeypatch.setattr(ndl, "_today", lambda: date(2026, 10, 15))
    _insert_pending(db, monkeypatch, code="600825", target="2026-10-13", as_of="2026-10-12")
    _insert_pending(db, monkeypatch, code="600519", target="2026-10-13", as_of="2026-10-12")
    monkeypatch.setattr(ndl, "_UNAVAILABLE_MARKET_MIN_BARS", 1)
    # 仓库已覆盖 10-13（全市场规模），但只有 600519 有当日 bar
    monkeypatch.setattr(
        ndl, "_warehouse_code_sets",
        lambda days: ({"600825", "600519"}, {d: {"600519"} for d in days}),
    )

    out = ndl.mark_unavailable(today=date(2026, 10, 15))
    assert out == {"marked": 1, "restored": 0}

    rows = {r["stock_code"]: r for r in ndl.list_recent(days=30, limit=50)}
    assert rows["600825"]["unavailable_reason"] == "停牌/无数据"
    assert rows["600519"]["unavailable_reason"] is None
    # 标记后不再被扫描（真正的跳过：不调用 _verify_row），汇总里单独给出这个口径
    scanned: list = []
    monkeypatch.setattr(ndl, "_verify_row", lambda conn, row: scanned.append(row["stock_code"]) or False)
    assert ndl.verify_pending() == 0
    assert scanned == ["600519"]
    assert ndl.stats(days=30)["unavailable"] == 1

    # 自愈：仓库后来补上了 10-13 的 bar → 标记被清掉，重新回到核对流程
    monkeypatch.setattr(
        ndl, "_warehouse_code_sets",
        lambda days: ({"600825", "600519"}, {d: {"600825", "600519"} for d in days}),
    )
    assert ndl.mark_unavailable(today=date(2026, 10, 15)) == {"marked": 0, "restored": 1}
    assert ndl.list_recent(days=30, code="600825")[0]["unavailable_reason"] is None


def test_mark_unavailable_skips_when_warehouse_lags(tmp_path, monkeypatch):
    """仓库整体还没刷到该交易日时绝不能判定：否则会把全市场误判成停牌。"""
    db = tmp_path / "ledger.db"
    # 固定台账窗口基准日，避免固定夹具随真实日期滑出 30 天保留窗口
    monkeypatch.setattr(ndl, "_today", lambda: date(2026, 10, 15))
    _insert_pending(db, monkeypatch, code="600825", target="2026-10-13", as_of="2026-10-12")
    monkeypatch.setattr(ndl, "_warehouse_code_sets", lambda days: ({"600825"}, {d: set() for d in days}))

    assert ndl.mark_unavailable(today=date(2026, 10, 15)) == {"marked": 0, "restored": 0}
    assert ndl.list_recent(days=30, code="600825")[0]["unavailable_reason"] is None
