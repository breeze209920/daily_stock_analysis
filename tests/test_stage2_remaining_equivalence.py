# -*- coding: utf-8 -*-
"""阶段 2 剩余项等价测试：ledger 公共底座与 collector 模板骨架。"""
from __future__ import annotations

import asyncio
from datetime import date

import pytest

from src.nodes.data_sync.collectors.stock.base import TemplateStockCollector
from src.services import ledger_base
from src.services.kronos.next_day_ledger import _round as kronos_round
from src.services.limit_up_prob_ledger import _round as lup_round
from src.services.quant.next_day_fusion_ledger import _round as fusion_round


@pytest.mark.parametrize("value,digits,expected", [
    (None, 3, None),
    ("abc", 3, None),
    (float("nan"), 3, None),
    (1.23456, 3, 1.235),
    (1.23456, 4, 1.2346),
    (0, 3, 0.0),
    ("2.5", 2, 2.5),
])
def test_round_number_equivalence(value, digits, expected):
    assert ledger_base.round_number(value, digits) == expected
    assert lup_round(value, digits) == expected
    assert fusion_round(value, digits) == expected
    assert kronos_round(value, digits) == expected


def test_ledger_connect_and_prune(tmp_path, monkeypatch):
    schema = """
    CREATE TABLE IF NOT EXISTS t_ledger (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        as_of_date TEXT NOT NULL
    );
    """
    path = tmp_path / "nested" / "ledger.db"

    calls: list = []
    conn = ledger_base.connect_ledger(path, schema, ensure_columns=lambda c: calls.append("ensure"))
    assert calls == ["ensure"]
    assert conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    for day in ("2026-01-01", "2026-12-01"):
        conn.execute("INSERT INTO t_ledger(as_of_date) VALUES (?)", (day,))
    conn.commit()
    conn.close()

    removed = ledger_base.prune_ledger(
        table="t_ledger",
        keep_days=10,
        default_days=30,
        connect=lambda: ledger_base.connect_ledger(path, schema),
        today=date(2026, 12, 17),
    )
    assert removed == 2
    check = ledger_base.connect_ledger(path, schema)
    assert [r[0] for r in check.execute("SELECT as_of_date FROM t_ledger")] == []
    check.close()

    assert ledger_base.prune_ledger(
        table="t_ledger",
        keep_days=0,
        default_days=30,
        connect=lambda: pytest.fail("should not connect"),
    ) == 0
    with pytest.raises(ValueError):
        ledger_base.prune_ledger(
            table="t_ledger; DROP TABLE t_ledger",
            keep_days=1,
            default_days=30,
            connect=lambda: pytest.fail("should not connect"),
        )


class _FakeCollector(TemplateStockCollector):
    name = "fake"
    LOG_LABEL = "fake collector"
    SKIP_LABEL = "Fake collector"
    COLLECTION = "fake_collection"

    async def _fetch_records(self, item, start_date, end_date):
        return [{"item": item}] if item != "empty" else []

    def _item_id(self, item):
        return f"item_{item}"


def test_template_collector_success_path(monkeypatch):
    from src.nodes.data_sync.collectors.stock import base as base_module

    calls = []

    class FakeManagers:
        async def get_latest_trade_date(self):
            return "20261217", None

        async def is_synced(self, name, day):
            calls.append(("is_synced", name, day))
            return False

        async def record_sync(self, **kwargs):
            calls.append(("record_sync", kwargs))

    monkeypatch.setattr(base_module, "data_source_manager", FakeManagers())
    monkeypatch.setattr(base_module, "mongo_manager", FakeManagers())

    collector = _FakeCollector()
    monkeypatch.setattr(collector, "_determine_sync_range_simple", lambda latest: _as_coro(("20261201", "20261217")))
    monkeypatch.setattr(collector, "_get_trade_dates", lambda s, e: _as_coro(["d1", "empty"]))
    monkeypatch.setattr(collector, "_write_buffer", lambda **kw: _as_coro(len(kw["buffer"])))

    result = asyncio.run(collector.collect())
    assert result["count"] == 1
    assert result["success_dates"] == 2
    assert result["failed_dates"] == 0
    assert result["start_date"] == "20261201"
    assert result["end_date"] == "20261217"
    assert result["message"] == "Synced 1 records (2/2 dates)"
    assert ("record_sync", {"sync_type": "fake", "sync_date": "20261217", "count": 1}) in calls


def _as_coro(value):
    async def inner():
        return value
    return inner()
