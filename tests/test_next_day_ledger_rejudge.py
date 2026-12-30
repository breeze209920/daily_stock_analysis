# -*- coding: utf-8 -*-
"""9:25 重判结果与竞价等级进入预测台账（next_day_forecasts）的留痕与分层统计。"""
from __future__ import annotations

import sqlite3

import pytest

from src.services.kronos import next_day_ledger as ndl


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "ledger.db"
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(path))
    monkeypatch.delenv("KRONOS_NEXT_DAY_LEDGER_DISABLE_WRITE", raising=False)
    ndl.ensure_schema()
    return path


def _seed(code="600001", target="2026-12-30", **overrides):
    summary = {
        "last_close": 10.0,
        "next_day_open": 10.1,
        "next_day_high": 10.4,
        "next_day_low": 9.8,
        "next_day_close": 10.2,
    }
    assert ndl.record_forecast(
        stock_code=code, stock_name="样例股", as_of_date="2026-12-29",
        target_date=target, summary=summary, engine_tier="engine", verify_on_record=False,
        now="2026-12-29T18:00:00+08:00", **overrides,
    )
    return ndl.forecast_for_day(code, target)


def _rejudge(**overrides):
    base = {
        "available": True,
        "checkpoint": "9:25",
        "method": "rejudge_v1",
        "open": 10.12,
        "high": 10.35,
        "low": 9.88,
        "close": 10.22,
        "gap_pct": 1.2,
        "confidence": 0.72,
        "data_quality": {"auction": "real", "overnight": "proxy"},
    }
    base.update(overrides)
    return base


def _row(db, code="600001", target="2026-12-30"):
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    try:
        return dict(conn.execute(
            "SELECT * FROM next_day_forecasts WHERE stock_code = ? AND target_date = ?",
            (code, target),
        ).fetchone())
    finally:
        conn.close()


def test_schema_migration_adds_rejudge_columns(db):
    """老库缺列时按增量迁移补齐，且不破坏既有预测行。"""
    conn = sqlite3.connect(db)
    conn.execute("DROP TABLE IF EXISTS next_day_forecasts")
    conn.execute(
        "CREATE TABLE next_day_forecasts ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, stock_code TEXT NOT NULL, "
        "target_date TEXT NOT NULL, as_of_date TEXT NOT NULL, "
        "predicted_at TEXT NOT NULL, anchor_close REAL NOT NULL, "
        "shrink_k REAL NOT NULL, pred_open REAL)"
    )
    conn.execute(
        "INSERT INTO next_day_forecasts "
        "(stock_code, target_date, as_of_date, predicted_at, anchor_close, shrink_k, pred_open) "
        "VALUES ('600001', '2026-12-30', '2026-12-29', '2026-12-29T18:00:00', 10.0, 1.0, 10.1)"
    )
    conn.commit()
    cols = {r[1] for r in conn.execute("PRAGMA table_info(next_day_forecasts)")}
    assert "auction_level" not in cols
    conn.close()

    ndl.ensure_schema()

    conn = sqlite3.connect(db)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(next_day_forecasts)")}
    assert {"auction_level", "auction_source", "rejudge_method", "rejudge_checkpoint",
            "rejudge_open", "rejudge_high", "rejudge_low", "rejudge_close",
            "rejudge_confidence", "rejudge_gap_pct", "rejudge_overnight", "rejudge_at"} <= cols
    assert conn.execute("SELECT pred_open FROM next_day_forecasts").fetchone()[0] == 10.1
    conn.close()


def test_record_rejudge_updates_existing_row_without_touching_prediction(db):
    _seed()
    before = _row(db)

    ok = ndl.record_rejudge(
        stock_code="600001.SH", target_date="2026-12-30",
        rejudge=_rejudge(), auction={"data_source": "auction_data", "is_fallback": False},
        now="2026-12-30T09:25:10+08:00",
    )

    assert ok is True
    after = _row(db)
    assert after["auction_level"] == "real"
    assert after["auction_source"] == "auction_data"
    assert after["rejudge_method"] == "rejudge_v1"
    assert after["rejudge_checkpoint"] == "9:25"
    assert after["rejudge_open"] == 10.12 and after["rejudge_close"] == 10.22
    assert after["rejudge_confidence"] == 0.72 and after["rejudge_gap_pct"] == 1.2
    assert after["rejudge_overnight"] == "proxy"
    assert after["rejudge_at"] == "2026-12-30T09:25:10"
    # 固定预测、锚点与实际值都不被改动
    for key in ("pred_open", "pred_high", "pred_low", "pred_close", "anchor_close", "actual_open"):
        assert after[key] == before[key]


def test_record_rejudge_is_idempotent_and_monotonic(db):
    _seed()
    at = "2026-12-30T09:25:10+08:00"
    assert ndl.record_rejudge(
        stock_code="600001", target_date="2026-12-30",
        rejudge=_rejudge(), now=at,
    ) is True
    # 相同数值不重复写库
    assert ndl.record_rejudge(
        stock_code="600001", target_date="2026-12-30",
        rejudge=_rejudge(), now=at,
    ) is False
    # 较早时间不覆盖较晚留痕
    assert ndl.record_rejudge(
        stock_code="600001", target_date="2026-12-30",
        rejudge=_rejudge(rejudge_open=9.0),
        now="2026-12-30T09:24:00+08:00",
    ) is False
    assert _row(db)["rejudge_open"] == 10.12

    # closed 检查点落定后不被盘中 9:25 结果覆盖，但新的 closed 可更新
    assert ndl.record_rejudge(
        stock_code="600001", target_date="2026-12-30",
        rejudge=_rejudge(checkpoint="closed", method="closed", open=10.13),
        now="2026-12-30T15:02:00+08:00",
    ) is True
    assert ndl.record_rejudge(
        stock_code="600001", target_date="2026-12-30",
        rejudge=_rejudge(open=10.14),
        now="2026-12-30T15:05:00+08:00",
    ) is False
    assert _row(db)["rejudge_open"] == 10.13
    assert ndl.record_rejudge(
        stock_code="600001", target_date="2026-12-30",
        rejudge=_rejudge(checkpoint="closed", method="closed", open=10.15),
        now="2026-12-30T15:06:00+08:00",
    ) is True
    assert _row(db)["rejudge_open"] == 10.15


def test_record_rejudge_guards_and_auction_fallback(db, monkeypatch):
    _seed()
    # 不存在预测行不新建
    assert ndl.record_rejudge(
        stock_code="600000", target_date="2026-12-30", rejudge=_rejudge(),
    ) is False
    assert ndl.record_rejudge(
        stock_code="600001", target_date="2026-12-30", rejudge={"available": False},
    ) is False
    # 无 data_quality.auction 时按 auction 证据来源回推代理等级
    assert ndl.record_rejudge(
        stock_code="600001", target_date="2026-12-30",
        rejudge=_rejudge(data_quality={}),
        auction={"data_source": "realtime_quote", "is_fallback": False},
        now="2026-12-30T09:25:20+08:00",
    ) is True
    assert _row(db)["auction_level"] == "proxy"
    assert _row(db)["auction_source"] == "realtime_quote"

    # 诊断模式（禁用写入）完全不写
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_DISABLE_WRITE", "1")
    assert ndl.record_rejudge(
        stock_code="600001", target_date="2026-12-30",
        rejudge=_rejudge(open=11.0), now="2026-12-30T09:25:30+08:00",
    ) is False
    assert _row(db)["rejudge_open"] == 10.12


def test_gap_stats_auction_level_and_rejudge_comparison():
    rows = [
        {
            "stock_code": "600001", "target_date": "2026-12-29",
            "anchor_close": 10.0, "pred_open": 10.1, "actual_open": 10.0,
            "pred_close": 10.2, "actual_close": 10.1,
            "auction_level": "real", "rejudge_checkpoint": "9:25",
            "rejudge_open": 10.01, "rejudge_close": 10.11,
        },
        {
            "stock_code": "600001", "target_date": "2026-12-30",
            "anchor_close": 10.0, "pred_open": 10.1, "actual_open": 10.0,
            "pred_close": 10.2, "actual_close": 10.1,
            "auction_level": "proxy", "rejudge_checkpoint": "closed",
            "rejudge_open": 10.08, "rejudge_close": 10.15,
        },
        {
            "stock_code": "600001", "target_date": "2026-12-31",
            "anchor_close": 10.0, "pred_open": 10.1, "actual_open": 10.0,
            "pred_close": 10.2, "actual_close": 10.1,
            "auction_level": "missing",
        },
    ]
    gap = ndl._gap_stats(rows)

    assert gap["auction_level"] == {"real": 1, "proxy": 1, "missing": 1}
    assert set(gap["by_auction_level"]) == {"real", "proxy", "missing"}
    assert gap["by_auction_level"]["real"]["n"] == 1
    assert gap["by_auction_level"]["missing"]["open_mape_pct"] == 1.0

    rj = gap["rejudge"]
    assert rj["n"] == 2
    assert rj["coverage_pct"] == 66.67
    assert rj["auction_level"] == {"real": 1, "proxy": 1}
    assert rj["checkpoints"] == {"9:25": 1, "closed": 1}
    # 固定开盘误差均 1.0%，重判分别 0.1% 与 0.8% → 平均 0.45%，胜率 100%
    assert rj["fixed_open_mape_pct"] == 1.0
    assert rj["rejudge_open_mape_pct"] == 0.45
    assert rj["rejudge_beat_fixed_pct"] == 100.0
    # 固定收盘误差均 (10.2-10.1)/10.1≈0.9901%，重判 0.0990% 与 0.4950%
    assert round(rj["fixed_close_mape_pct"], 3) == 0.99
    assert round(rj["rejudge_close_mape_pct"], 3) == 0.297
    assert rj["by_auction_level"]["real"]["rejudge_open_mape_pct"] == 0.1


def test_jiayi_live_endpoint_persists_rejudge(monkeypatch):
    """实时接口在产出重判时调用留痕，失败不影响行情返回。"""
    import asyncio

    from api.v1.endpoints import jiayi_score as ep

    calls = []
    monkeypatch.setattr(
        ep, "lookup_scores",
        lambda codes: {"600001": {"name": "样例股", "trade_date": "2026-12-30",
                                  "prediction": {"open": 10.1, "high": 10.4, "low": 9.8,
                                                 "close": 10.2, "prev_close": 10.0,
                                                 "target_date": "2026-12-30"}}},
    )
    import src.services.kline_service as kline_service

    monkeypatch.setattr(
        kline_service, "fetch_realtime_quote",
        lambda code: {"price": 10.12, "open": 10.12, "high": 10.12, "low": 10.12,
                      "prev_close": 10.0, "market_phase": "premarket",
                      "is_trading": False, "trade_date": "2026-12-30"},
    )
    import src.services.intraday_realtime_adapter as rt

    monkeypatch.setattr(
        rt, "build_rejudge_inputs", lambda **kwargs: {"auction": {"data_source": "auction_data"}})
    monitor_out = {
        "dynamic": {"trade_date": "2026-12-30"},
        "rejudge": {"available": True, "open": 10.12},
    }
    monkeypatch.setattr(ep, "build_live_monitor", lambda *a, **kw: dict(monitor_out))
    monkeypatch.setattr(
        ndl, "record_rejudge",
        lambda **kw: calls.append(kw) or True,
    )
    # 避免动态四价留痕额外写库
    import src.services.intraday_four_price_ledger as ifp
    monkeypatch.setattr(ifp, "record_snapshot", lambda **kw: True)

    payload = asyncio.run(ep.get_live_monitor(codes="600001"))

    assert payload["success"] is True
    assert len(calls) == 1
    assert calls[0]["stock_code"] == "600001"
    assert calls[0]["target_date"] == "2026-12-30"
    assert calls[0]["rejudge"] == monitor_out["rejudge"]
    assert calls[0]["auction"] == {"data_source": "auction_data"}
