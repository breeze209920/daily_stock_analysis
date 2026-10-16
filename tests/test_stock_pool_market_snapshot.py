# -*- coding: utf-8 -*-
"""共享池聚合「市场涨跌统计」的回归（只读、一次查询、不抓数）。

动机：分钟级盯盘每 5 分钟取一次市场情绪，而 `get_market_stats()` 在没配 TickFlow 时
回落成**全市场实时快照抓取**（akshare 分页 59 页，实测 1~2 分钟）。池子本来就在按
10 分钟刷新，直接聚合即可。这里锁住口径（当日、新鲜度、涨跌停）与失败语义
（覆盖不足必须返回 None 让调用方回落实时源，不能拿半池子当全市场）。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

from src.services import stock_pool


def _make_db(path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE stock_pool (
            code TEXT PRIMARY KEY, name TEXT, payload_json TEXT,
            data_ts TEXT, updated_at TEXT, analysis_status TEXT, source TEXT
        );
        """
    )
    return conn


def _insert(conn, code, *, name="样例", change=1.0, price=10.0, prev_close=10.0,
            trade_date="2026-10-16", data_ts="2026-10-16T10:30:00+08:00") -> None:
    payload = {
        "price": price, "change_pct": change, "prev_close": prev_close,
        "trade_date": trade_date,
    }
    conn.execute(
        "INSERT OR REPLACE INTO stock_pool (code, name, payload_json, data_ts, updated_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (code, name, json.dumps(payload), data_ts, data_ts),
    )


def test_aggregate_counts_only_today_and_fresh_rows(tmp_path, monkeypatch):
    db = tmp_path / "pool.db"
    conn = _make_db(db)
    now = datetime(2026, 10, 16, 10, 35)
    for i in range(10):        # 涨
        _insert(conn, f"60000{i}", change=1.5)
    for i in range(6):         # 跌
        _insert(conn, f"00000{i}", change=-2.0)
    for i in range(4):         # 平
        _insert(conn, f"30000{i}", change=0.0)
    _insert(conn, "600999", change=3.0, trade_date="2026-10-15")            # 非当日 → 不计
    _insert(conn, "600998", change=3.0,
            data_ts=(now - timedelta(minutes=30)).isoformat())             # 过期 → 不计
    conn.execute(
        "INSERT INTO stock_pool (code, name, payload_json, data_ts) VALUES (?,?,?,?)",
        ("600997", "无涨跌幅", json.dumps({"price": 10.0, "trade_date": "2026-10-16"}),
         now.isoformat()),)                                                 # 缺涨跌幅 → 不计
    conn.commit()
    conn.close()

    stats = stock_pool.aggregate_market_snapshot(
        db_path=str(db), now=now, min_coverage=5, max_age_seconds=900)

    assert stats is not None
    assert stats["up_count"] == 10
    assert stats["down_count"] == 6
    assert stats["flat_count"] == 4
    assert stats["pool_fresh"] == 20
    assert stats["pool_rows"] == 23
    assert stats["stats_source"] == "pool"


def test_aggregate_counts_limit_up_with_board_rules(tmp_path, monkeypatch):
    """涨跌停按板块口径（price_limit）判定，算不出就不计——不在这里自己发明阈值。"""
    db = tmp_path / "pool.db"
    conn = _make_db(db)
    now = datetime(2026, 10, 16, 10, 35)
    _insert(conn, "600000", change=10.0, price=11.0, prev_close=10.0)   # 命中涨停价 11.0
    _insert(conn, "600001", change=-10.0, price=9.0, prev_close=10.0)   # 命中跌停价 9.0
    _insert(conn, "600002", change=1.0, price=10.1, prev_close=10.0)    # 普通上涨
    conn.commit()
    conn.close()

    monkeypatch.setattr(
        "src.core.price_limit.limit_prices",
        lambda code, prev_close, as_of=None, name=None: (11.0, 9.0))

    stats = stock_pool.aggregate_market_snapshot(
        db_path=str(db), now=now, min_coverage=1)

    assert stats is not None
    assert stats["limit_up_count"] == 1
    assert stats["limit_down_count"] == 1


def test_aggregate_returns_none_when_coverage_insufficient(tmp_path):
    """覆盖不足必须返回 None（调用方回落实时源），不能拿半池子当全市场。"""
    db = tmp_path / "pool.db"
    conn = _make_db(db)
    now = datetime(2026, 10, 16, 10, 35)
    _insert(conn, "600000", change=1.0)
    conn.commit()
    conn.close()

    assert stock_pool.aggregate_market_snapshot(
        db_path=str(db), now=now, min_coverage=500) is None


def test_aggregate_is_silent_when_table_missing(tmp_path):
    """表不存在（新库/未建池）= 没有可聚合的数据，返回 None，不抛错。"""
    db = tmp_path / "empty.db"
    sqlite3.connect(str(db)).close()
    assert stock_pool.aggregate_market_snapshot(db_path=str(db), min_coverage=1) is None
