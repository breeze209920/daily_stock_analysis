# -*- coding: utf-8 -*-
"""四条铁律历史命中回测脚本测试（合成仓库回放）。"""

from __future__ import annotations

import importlib.util
from datetime import date, timedelta
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

_ROOT = Path(__file__).resolve().parent.parent
_SCRIPT = _ROOT / "scripts" / "backtest_turnover_volume_rules.py"
_SPEC = importlib.util.spec_from_file_location("backtest_turnover_volume_rules", _SCRIPT)
_BT = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(_BT)

from src.services.quant.turnover_volume_rules import judge_turnover_volume_cross  # noqa: E402


def _synthetic_warehouse(path: Path) -> None:
    """构造两个标的、70 根日线的合成仓库（含 turnover_rate / volume_ratio 列）。"""
    con = duckdb.connect(str(path))
    con.execute("CREATE TABLE daily_bars (code VARCHAR, trade_date DATE, open DOUBLE, high DOUBLE,"
                " low DOUBLE, close DOUBLE, volume DOUBLE, amount DOUBLE, pct_chg DOUBLE,"
                " ma5 DOUBLE, ma10 DOUBLE, ma20 DOUBLE, volume_ratio DOUBLE, turnover_rate DOUBLE)")
    rows = []
    start = date(2026, 1, 1)
    for code, base, trend in (("600001", 10.0, 1.002), ("000001", 20.0, 0.998)):
        close = base
        for i in range(70):
            close = base * trend ** i
            rows.append((code, start + timedelta(days=i), close * 0.99, close * 1.01,
                         close * 0.99, close, 1e6, 1e9, 0.0, close, close, close,
                         1.5 if i == 69 else 1.0, 6.0 if i == 69 else 3.0))
    con.executemany("INSERT INTO daily_bars VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    con.close()


def test_load_samples_computes_position_and_forward_returns(tmp_path) -> None:
    db = tmp_path / "w.duckdb"
    _synthetic_warehouse(db)
    df = _BT.load_samples(db, limit_stocks=None, min_date="2026-01-01")
    assert len(df) >= 120  # 两标的 × 70 根，含120日窗口后过滤（窗口不足则 pos 为 NaN 被过滤）
    assert {"code", "trade_date", "pos120", "turnover_rate", "volume_ratio", "ret1", "ret3", "ret5"} <= set(df.columns)
    assert df["turnover_rate"].notna().all()
    assert df["pos120"].notna().all()


def test_bucket_matches_shared_rule_function() -> None:
    rng = np.random.default_rng(7)
    df = pd.DataFrame({
        "turnover_rate": rng.uniform(0, 30, 5000),
        "volume_ratio": rng.uniform(0, 8, 5000),
        "pos120": rng.uniform(0, 1, 5000),
    })
    b = _BT.bucket(df)
    for i in range(len(df)):
        s, _ = judge_turnover_volume_cross(
            float(df["turnover_rate"].iloc[i]),
            float(df["volume_ratio"].iloc[i]),
            float(df["pos120"].iloc[i]),
        )
        assert b["scenario"].iloc[i] == (s or "未命中")


def test_aggregate_produces_baseline_and_buckets() -> None:
    df = pd.DataFrame({
        "scenario": ["高换手低量比（资金撤退）"] * 3 + ["未命中"] * 2,
        "ret1": [0.01, -0.01, 0.02, 0.0, 0.03],
        "ret3": [0.03, -0.02, 0.01, 0.01, 0.05],
        "ret5": [0.05, 0.0, 0.03, 0.02, 0.06],
    })
    res = _BT.aggregate(df)
    by_scenario = dict(zip(res["scenario"], res["n"], strict=False))
    assert by_scenario["高换手低量比（资金撤退）"] == 3
    assert by_scenario["全样本基线"] == 5
    base = res[res["scenario"] == "全样本基线"].iloc[0]
    assert abs(base["hit1"] - 60.0) < 1e-6  # 3/5 正收益


def test_script_render_md_contains_headers(tmp_path) -> None:
    db = tmp_path / "w.duckdb"
    _synthetic_warehouse(db)
    df = _BT.load_samples(db)
    res = _BT.aggregate(_BT.bucket(df))
    md = _BT.render_md(res)
    assert "四条铁律" in md
    assert "全样本基线" in md
