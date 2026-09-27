# -*- coding: utf-8 -*-
"""换手率覆盖（Baostock）回归：请求预算 / 黑名单熔断即停 / 空值不写成 0 / dry-run。

全程离线：Baostock 会话与取数函数一律用假实现替换。
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import duckdb
import pandas as pd
import pytest

from data_provider import baostock_fetcher as bs_mod
from scripts import build_daily_warehouse as warehouse


@pytest.fixture(autouse=True)
def _reset_state():
    """每个用例前后重置 Baostock 会话状态与本次运行计数器。"""
    bs_mod._reset_baostock_state()
    warehouse._begin_baostock_run()
    yield
    bs_mod._reset_baostock_state()
    warehouse._begin_baostock_run()


def _make_warehouse(tmp_path, monkeypatch, rows):
    """在 tmp_path 建库并写入 daily_bars 行：(code, trade_date, volume, close, turnover_rate)。"""
    db_path = tmp_path / "warehouse.duckdb"
    monkeypatch.setattr(warehouse, "WAREHOUSE_PATH", db_path)
    con = warehouse._duck_conn()
    try:
        con.executemany(
            "INSERT INTO daily_bars (code, trade_date, volume, close, turnover_rate) "
            "VALUES (?, ?, ?, ?, ?)",
            rows,
        )
    finally:
        con.close()
    return db_path


def _args(**kwargs) -> SimpleNamespace:
    base = {"since": "", "budget": 0, "dry_run": False, "limit": 0}
    base.update(kwargs)
    return SimpleNamespace(**base)


def _read_turnover(db_path, code: str = "000001"):
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        return dict(
            con.execute(
                "SELECT trade_date, turnover_rate FROM daily_bars WHERE code = ?",
                [code],
            ).fetchall()
        )
    finally:
        con.close()


# ----------------------------------------------------------------------
# ① 请求预算用尽后不再请求
# ----------------------------------------------------------------------
def test_backfill_stops_when_budget_exhausted(tmp_path, monkeypatch) -> None:
    codes = [f"00000{i}" for i in range(1, 6)]
    rows = [(code, date(2026, 9, 18), 100.0, 10.0, None) for code in codes]
    db_path = _make_warehouse(tmp_path, monkeypatch, rows)
    monkeypatch.setattr(warehouse, "build_a_share_pool", lambda force=False: [{"code": c} for c in codes])
    monkeypatch.setattr(warehouse, "_ensure_baostock", lambda: True)
    monkeypatch.setattr(bs_mod, "is_baostock_available", lambda: True)

    fetched: list[str] = []

    def _fake_fetch(code, start_date, end_date):
        if not warehouse._baostock_request_slot():
            return None
        fetched.append(code)
        return pd.DataFrame({"trade_date": [date(2026, 9, 18)], "turnover_rate": [1.5]})

    monkeypatch.setattr(warehouse, "_fetch_baostock_turnover", _fake_fetch)

    assert warehouse._backfill_turnover_main(_args(budget=3)) == 0

    assert len(fetched) == 3  # 请求次数 == budget
    run = warehouse._baostock_run_snapshot()
    assert run["used"] == 3
    assert run["stopped"] is True
    assert run["skipped_budget"] == 1
    assert "预算" in run["stop_reason"]

    got = _read_turnover(db_path, "000004")
    assert got[date(2026, 9, 18)] is None  # 预算用尽后未请求，保持 NULL


# ----------------------------------------------------------------------
# ② 黑名单后立即停止（后续标的未被请求）
# ----------------------------------------------------------------------
def test_blacklist_stops_run_immediately(tmp_path, monkeypatch) -> None:
    codes = ["000001", "000002", "000003", "000004"]
    rows = [(code, date(2026, 9, 18), 100.0, 10.0, None) for code in codes]
    _make_warehouse(tmp_path, monkeypatch, rows)
    monkeypatch.setattr(warehouse, "build_a_share_pool", lambda force=False: [{"code": c} for c in codes])
    monkeypatch.setattr(warehouse, "_ensure_baostock", lambda: True)
    monkeypatch.setattr(bs_mod, "is_baostock_available", lambda: True)

    sessions: list[int] = []

    class _BoomSession:
        def __enter__(self):
            sessions.append(1)
            raise bs_mod.DataFetchError("Baostock 登录失败: 10001011 黑名单用户")

        def __exit__(self, *exc_info):
            return False

    monkeypatch.setattr(bs_mod, "baostock_session", lambda *a, **k: _BoomSession())

    assert warehouse._backfill_turnover_main(_args(budget=100)) == 0

    assert len(sessions) == 1  # 第一只触发黑名单熔断后，剩余标的未被请求
    run = warehouse._baostock_run_snapshot()
    assert run["used"] == 1
    assert run["stopped"] is True


# ----------------------------------------------------------------------
# ③ 空 turn 不再写成 0
# ----------------------------------------------------------------------
def test_overlay_skips_missing_turn_values(tmp_path, monkeypatch) -> None:
    rows = [
        ("000001", date(2026, 9, 16), 100.0, 10.0, 3.3),   # 主源已有值；turn 缺失 → 不得改成 0
        ("000001", date(2026, 9, 17), 100.0, 10.0, None),  # 缺失 → 写入 2.5
        ("000001", date(2026, 9, 18), 100.0, 10.0, None),  # turn 缺失 → 保持 NULL
    ]
    db_path = _make_warehouse(tmp_path, monkeypatch, rows)
    monkeypatch.setattr(
        warehouse,
        "_fetch_baostock_turnover",
        lambda code, start_date, end_date: pd.DataFrame(
            {
                "trade_date": pd.to_datetime(["2026-09-16", "2026-09-17", "2026-09-18"]).date,
                "turnover_rate": [float("nan"), 2.5, float("nan")],
            }
        ),
    )

    con = warehouse._duck_conn()
    try:
        written = warehouse._overlay_turnover(con, "000001", "2026-09-01", "2026-09-30")
    finally:
        con.close()

    assert written == 1  # 只有非空值被写入
    got = _read_turnover(db_path)
    assert got[date(2026, 9, 16)] == 3.3  # 主源原值保留，未被空值覆盖成 0
    assert got[date(2026, 9, 17)] == 2.5
    assert got[date(2026, 9, 18)] is None  # 缺失仍为 NULL，不伪装成 0


def test_fetch_turnover_drops_missing_and_keeps_real_zero(monkeypatch) -> None:
    class _Rows:
        error_code = "0"
        error_msg = ""
        fields = ["date", "turn"]

        def __init__(self, data):
            self._data = list(data)
            self._index = -1

        def next(self) -> bool:
            self._index += 1
            return self._index < len(self._data)

        def get_row_data(self):
            return self._data[self._index]

    class _Session:
        def __init__(self, data):
            self._data = data

        def __enter__(self):
            class _Bs:
                def __init__(self, data):
                    self._data = data

                def query_history_k_data_plus(self, *args, **kwargs):
                    return _Rows(self._data)

            return _Bs(self._data)

        def __exit__(self, *exc_info):
            return False

    session_data = [["2026-09-18", ""], ["2026-09-17", "1.500000"], ["2026-09-16", "0.000000"]]
    monkeypatch.setattr(bs_mod, "baostock_session", lambda *a, **k: _Session(session_data))
    warehouse._begin_baostock_run(10)

    df = warehouse._fetch_baostock_turnover("000001", "2026-09-01", "2026-09-30")

    assert df is not None
    assert set(df["turnover_rate"]) == {1.5, 0.0}  # 0.000000 是真实停牌值，保留
    assert len(df) == 2  # 空字符串那一行被丢弃
    assert warehouse._baostock_run_snapshot()["success"] == 1

    monkeypatch.setattr(bs_mod, "baostock_session", lambda *a, **k: _Session([["2026-09-18", ""]]))
    assert warehouse._fetch_baostock_turnover("000002", "2026-09-01", "2026-09-30") is None


def test_fetch_turnover_skips_bse_without_consuming_budget(monkeypatch) -> None:
    """北交所 Baostock 无覆盖：不拼假 sz. 代码、不占请求预算、也不计失败。

    修复前此处会发出 sz.920748 这类假代码请求：拿不到数据，却白耗预算并把
    「源不覆盖」记成「失败」，极端情况下黑名单熔断还会中止整轮覆盖。
    """
    def _boom(*args, **kwargs):
        raise AssertionError("北交所不应发起 Baostock 请求")

    monkeypatch.setattr(bs_mod, "baostock_session", _boom)
    warehouse._begin_baostock_run(10)

    for code in ["920748", "430047", "830799", "870204", "880001"]:
        assert warehouse._fetch_baostock_turnover(code, "2026-09-01", "2026-09-30") is None

    run = warehouse._baostock_run_snapshot()
    assert run["used"] == 0  # 未占用请求预算
    assert run["failed"] == 0  # 不计入失败
    assert run["rows"] == 0


# ----------------------------------------------------------------------
# ④ --dry-run 不发请求只统计
# ----------------------------------------------------------------------
def test_dry_run_makes_no_request(tmp_path, monkeypatch) -> None:
    codes = ["000001", "000002"]
    rows = [(code, date(2026, 9, 18), 100.0, 10.0, None) for code in codes]
    db_path = _make_warehouse(tmp_path, monkeypatch, rows)

    def _boom(*args, **kwargs):
        raise AssertionError("dry-run 不应发起任何请求")

    monkeypatch.setattr(warehouse, "_ensure_baostock", _boom)
    monkeypatch.setattr(warehouse, "_fetch_baostock_turnover", _boom)

    assert warehouse._backfill_turnover_main(_args(dry_run=True)) == 0

    got = _read_turnover(db_path, "000001")
    assert got[date(2026, 9, 18)] is None  # 未写入任何数据


# ----------------------------------------------------------------------
# --since：只补该日期之后的缺失
# ----------------------------------------------------------------------
def test_missing_targets_respect_since(tmp_path, monkeypatch) -> None:
    rows = [
        ("000001", date(2026, 6, 1), 100.0, 10.0, None),
        ("000001", date(2026, 9, 18), 100.0, 10.0, None),
        ("000002", date(2026, 6, 1), 100.0, 10.0, None),
        ("000003", date(2026, 9, 18), 100.0, 10.0, 1.0),
    ]
    _make_warehouse(tmp_path, monkeypatch, rows)

    con = warehouse._duck_conn()
    try:
        targets = warehouse._missing_turnover_targets(con, "2026-07-01")
    finally:
        con.close()

    assert set(targets) == {"000001"}  # 000002 的缺失早于 since，000003 无缺失
    assert targets["000001"]["start"] == "2026-09-18"
    assert targets["000001"]["missing_rows"] == 1


def test_backfill_rejects_invalid_since(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(warehouse, "WAREHOUSE_PATH", tmp_path / "warehouse.duckdb")
    assert warehouse._backfill_turnover_main(_args(since="2026/07/01")) == 2


# ----------------------------------------------------------------------
# ⑤ 北交所标的剔除：Baostock 不覆盖，不发请求也不计失败
# ----------------------------------------------------------------------
def test_backfill_excludes_bse_codes(tmp_path, monkeypatch) -> None:
    codes = ["000001", "920201", "430047", "831010"]
    rows = [(code, date(2026, 9, 18), 100.0, 10.0, None) for code in codes]
    _make_warehouse(tmp_path, monkeypatch, rows)
    monkeypatch.setattr(
        warehouse, "build_a_share_pool", lambda force=False: [{"code": c} for c in codes]
    )
    monkeypatch.setattr(warehouse, "_ensure_baostock", lambda: True)
    monkeypatch.setattr(bs_mod, "is_baostock_available", lambda: True)

    # 代码判定：北交所前缀命中，沪深不命中
    assert warehouse._is_bse_code("920201") is True
    assert warehouse._is_bse_code("430047") is True
    assert warehouse._is_bse_code("831010") is True
    assert warehouse._is_bse_code("000001") is False
    assert warehouse._is_bse_code("688001") is False

    fetched: list[str] = []

    def _fake_fetch(code, start_date, end_date):
        if not warehouse._baostock_request_slot():
            return None
        fetched.append(code)
        return pd.DataFrame({"trade_date": [date(2026, 9, 18)], "turnover_rate": [1.5]})

    monkeypatch.setattr(warehouse, "_fetch_baostock_turnover", _fake_fetch)

    assert warehouse._backfill_turnover_main(_args(budget=100)) == 0

    assert fetched == ["000001"]  # 三只北交所标的未走 Baostock
    run = warehouse._baostock_run_snapshot()
    assert run["used"] == 1
    assert run["failed"] == 0  # 剔除后不再计入失败


# ----------------------------------------------------------------------
# ⑥ 北交所标的改走「运行时探测」的备用源；写入不计入 Baostock 汇总
# ----------------------------------------------------------------------
def test_bse_backfill_uses_probed_fallback(tmp_path, monkeypatch) -> None:
    rows = [("920001", date(2026, 9, 18), 100.0, 10.0, None)]
    db_path = _make_warehouse(tmp_path, monkeypatch, rows)
    monkeypatch.setattr(warehouse, "build_a_share_pool", lambda force=False: [{"code": "920001"}])
    monkeypatch.setattr(warehouse, "_ensure_baostock", lambda: True)
    monkeypatch.setattr(bs_mod, "is_baostock_available", lambda: True)
    monkeypatch.setenv("DSA_TURNOVER_FALLBACK_INTERVAL_SECONDS", "0")

    calls: list[str] = []

    def _fake_fallback(code, start_date, end_date):
        calls.append(code)
        return pd.DataFrame({"trade_date": [date(2026, 9, 18)], "turnover_rate": [2.5]})

    monkeypatch.setattr(
        warehouse, "_probe_turnover_fallback", lambda con: ("sina", _fake_fallback)
    )

    assert warehouse._backfill_turnover_main(_args(budget=10)) == 0

    assert calls == ["920001"]  # 北交所标的走备用源
    assert _read_turnover(db_path, "920001")[date(2026, 9, 18)] == 2.5
    # 备用源写入不计入 Baostock 运行汇总
    run = warehouse._baostock_run_snapshot()
    assert run["rows"] == 0
    assert run["used"] == 0


def test_probe_turnover_fallback_requires_matching_scale(tmp_path, monkeypatch) -> None:
    """探测必须与仓库既有 Baostock 值口径一致；只靠「有数据」不能通过。"""
    rows = [
        ("000001", date(2026, 9, 16), 100.0, 10.0, 1.0),
        ("000001", date(2026, 9, 17), 100.0, 10.0, 2.0),
        ("000001", date(2026, 9, 18), 100.0, 10.0, 3.0),
    ]
    _make_warehouse(tmp_path, monkeypatch, rows)
    days = [date(2026, 9, 16), date(2026, 9, 17), date(2026, 9, 18)]

    def _wrong_scale(code, start_date, end_date):
        return pd.DataFrame({"trade_date": days, "turnover_rate": [0.01, 0.02, 0.03]})

    con = warehouse._duck_conn()
    try:
        monkeypatch.setattr(
            warehouse, "TURNOVER_FALLBACK_FETCHERS",
            {"sina": _wrong_scale, "tencent": _wrong_scale},
        )
        assert warehouse._probe_turnover_fallback(con) is None  # 口径不符 → 全部弃用

        def _right_scale(code, start_date, end_date):
            return pd.DataFrame({"trade_date": days, "turnover_rate": [1.0, 2.0, 3.0]})

        monkeypatch.setattr(
            warehouse, "TURNOVER_FALLBACK_FETCHERS", {"sina": _right_scale}
        )
        probe = warehouse._probe_turnover_fallback(con)
    finally:
        con.close()

    assert probe is not None
    assert probe[0] == "sina"  # 按候选顺序取首个通过者
    assert probe[1] is _right_scale
