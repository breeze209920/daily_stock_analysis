# -*- coding: utf-8 -*-
"""盘后全量四价的「同批预取日线」回归（2026-10-24）。

动机：引擎档每只要单独开一次 DuckDB 读连接（线上 45–93ms/只），全市场 5.4k 只
要 4–8 CPU·分钟。改为按块 ``code IN (...)`` 一次读取后，必须守住三条契约：

1. 预取注入只在 freshness 判定通过时生效——数据不新鲜仍要走联网/实时注入分支；
2. 注入路径与单只读取列口径完全一致（否则清洗/指标会悄悄换口径）；
3. 交易时段不启用预取（锚点必须用实时行情），盘后批量才注入。
"""

from __future__ import annotations

from datetime import date, timedelta

import duckdb
import pandas as pd
import pytest

from src.services.kronos import service as kronos_service
from src.services.quant import next_day_four_price_all as fp_all


def _synthetic_history(rows: int = 60) -> pd.DataFrame:
    today = date.today()
    dates = [today - timedelta(days=rows - 1 - index) for index in range(rows)]
    closes = [10.0 + index * 0.01 for index in range(rows)]
    return pd.DataFrame(
        {
            "date": dates,
            "open": [value - 0.02 for value in closes],
            "high": [value + 0.05 for value in closes],
            "low": [value - 0.05 for value in closes],
            "close": closes,
            "volume": [1_000_000.0] * rows,
            "amount": [10_000_000.0] * rows,
            "pct_chg": [0.1] * rows,
            "ma5": closes,
            "ma10": closes,
            "ma20": closes,
            "volume_ratio": [1.0] * rows,
            "turnover_rate": [1.0] * rows,
        }
    )


def test_prepare_history_prefers_preset_and_skips_single_query(monkeypatch):
    preset = _synthetic_history()
    monkeypatch.setattr(kronos_service, "_warehouse_history_is_fresh", lambda *a, **k: True)
    monkeypatch.setattr(
        kronos_service,
        "_load_warehouse_history",
        lambda code: (_ for _ in ()).throw(AssertionError("注入命中时不应再单只查询仓库")),
    )

    frame, source = kronos_service._prepare_history_df(
        "600519", 120, manager=object(), require_intraday=True, preset_df=preset,
    )

    assert frame is not None and not frame.empty
    assert source == "warehouse.duckdb"
    # 下游口径：date → timestamps，且仍截取到 lookback 内
    assert "timestamps" in frame.columns
    assert len(frame) <= 120


def test_prepare_history_falls_back_when_preset_not_fresh(monkeypatch):
    preset = _synthetic_history()
    calls: list[str] = []

    class _Manager:
        def get_daily_data(self, code, days=0, min_rows=0, **kwargs):
            calls.append(code)
            return None, "network"

    monkeypatch.setattr(kronos_service, "_warehouse_history_is_fresh", lambda *a, **k: False)

    frame, source = kronos_service._prepare_history_df(
        "600519", 120, manager=_Manager(), require_intraday=True, preset_df=preset,
    )

    assert calls == ["600519"]                 # 不新鲜 → 仍走联网分支
    assert frame is not None and not frame.empty  # 联网失败时回退到预取的仓库快照
    assert source == "warehouse.duckdb"


def test_bulk_reader_returns_same_columns_per_code(tmp_path, monkeypatch):
    warehouse = tmp_path / "warehouse.duckdb"
    connection = duckdb.connect(str(warehouse))
    connection.execute(
        """
        CREATE TABLE daily_bars (
            code VARCHAR, trade_date DATE, open DOUBLE, high DOUBLE, low DOUBLE,
            close DOUBLE, volume DOUBLE, amount DOUBLE, pct_chg DOUBLE,
            ma5 DOUBLE, ma10 DOUBLE, ma20 DOUBLE, volume_ratio DOUBLE, turnover_rate DOUBLE
        )
        """
    )
    rows = [
        ("600519", date(2026, 10, 22), 10.0, 10.2, 9.9, 10.1, 100.0, 1000.0, 1.0, 10.0, 10.0, 10.0, 1.0, 1.0),
        ("600519", date(2026, 10, 23), 10.1, 10.3, 10.0, 10.2, 110.0, 1100.0, 1.0, 10.1, 10.1, 10.1, 1.1, 1.2),
        ("000001", date(2026, 10, 23), 5.0, 5.1, 4.9, 5.05, 90.0, 900.0, 0.5, 5.0, 5.0, 5.0, 0.9, 0.8),
    ]
    connection.executemany("INSERT INTO daily_bars VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    connection.close()

    monkeypatch.setenv("KRONOS_WAREHOUSE_PATH", str(warehouse))

    frames = kronos_service.load_warehouse_history_bulk(["600519", "000001", "600519", ""])

    assert set(frames) == {"600519", "000001"}
    assert len(frames["600519"]) == 2
    # 与单只读取的列完全一致（批量结果里不能残留 code 列）
    assert list(frames["600519"].columns) == [
        "date", "open", "high", "low", "close", "volume", "amount", "pct_chg",
        "ma5", "ma10", "ma20", "volume_ratio", "turnover_rate",
    ]
    assert "code" not in frames["000001"].columns


def test_build_all_passes_preset_only_outside_trading_window(tmp_path, monkeypatch):
    captured: list[object] = []
    preset = _synthetic_history()

    monkeypatch.setattr(
        "src.services.quant.jiayi_composite_score._load_quant_universe",
        lambda: {"600519": {"name": "贵州茅台"}},
    )
    monkeypatch.setattr(
        fp_all,
        "_ledger_write_window_ok",
        lambda *a, **k: True,
    )
    monkeypatch.setattr(
        "src.services.kronos.service.load_warehouse_history_bulk",
        lambda codes: {"600519": preset},
    )
    monkeypatch.setattr(
        "src.services.quant.jiayi_composite_score.predict_ohlc",
        lambda code, tier="engine", preset_df=None, **_: (
            captured.append(preset_df) or {
                "open": 10.0, "high": 10.2, "low": 9.9, "close": 10.1,
                "prev_close": 10.0, "source": "engine",
                "as_of_date": "2026-10-23", "target_date": "2026-10-26",
            }
        ),
    )

    fp_all.build_all(codes=["600519"], out_path=str(tmp_path / "a.json"), record_ledger=False)
    assert captured == [preset]

    captured.clear()
    monkeypatch.setattr(fp_all, "_ledger_write_window_ok", lambda *a, **k: False)
    fp_all.build_all(codes=["600519"], out_path=str(tmp_path / "b.json"), record_ledger=False)
    assert captured == [None]  # 盘中不注入预取
