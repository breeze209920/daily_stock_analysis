# -*- coding: utf-8 -*-
"""线上台账方向能力诊断：命中率必须与恒定基线同批同分母对照。

背景：日频次日方向弱可预测，长期上涨/下跌比例本身就不均衡。只报一个
「方向命中率 52.9%」会让人误以为模型有方向能力，实际可能还跑不赢
「永远猜跌」。本测试固定这个诚实口径，防止后续改动把基线悄悄换掉。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from src.services.kronos import next_day_ledger as ndl

_SHANGHAI = ZoneInfo("Asia/Shanghai")


def _today() -> str:
    return datetime.now(_SHANGHAI).date().isoformat()


def _insert_row(conn: sqlite3.Connection, *, stock_code: str, actual_close: float,
                pred_close: float, anchor_close: float = 10.0) -> None:
    """写一条已核对记录；high/low 给足包络，避免被质量校验排除。"""
    high = max(actual_close, pred_close, anchor_close) + 0.5
    low = min(actual_close, pred_close, anchor_close) - 0.5
    if low <= 0:
        low = 0.01
    today = _today()
    row = {
        "stock_code": stock_code,
        "stock_name": f"N{stock_code}",
        "market": "main",
        "as_of_date": today,
        "target_date": today,
        "predicted_at": today + "T17:00:00",
        "created_at": today + "T17:00:00",
        "verified_at": today + "T18:40:00",
        "shrink_k": 1.0,
        "confidence": 50.0,
        "anchor_close": anchor_close,
        "pred_open": anchor_close,
        "pred_high": high,
        "pred_low": low,
        "pred_close": pred_close,
        "actual_open": anchor_close,
        "actual_high": high,
        "actual_low": low,
        "actual_close": actual_close,
        "raw_open": None, "raw_high": None, "raw_low": None, "raw_close": None,
        "range_low": None, "range_high": None, "range_risk": None,
    }
    cols = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    conn.execute(f"INSERT INTO next_day_forecasts ({cols}) VALUES ({marks})", tuple(row.values()))


def _seed(db_path, monkeypatch, rows) -> None:
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(db_path))
    conn = ndl._connect()
    try:
        for index, (actual, pred) in enumerate(rows):
            _insert_row(conn, stock_code=f"600{index:03d}", actual_close=actual, pred_close=pred)
        conn.commit()
    finally:
        conn.close()


# 6 个真实上涨日 / 2 个真实下跌日 → 恒定看涨基线 75%。
# 预测命中 5/8 = 62.5%：看起来「过半」，实际比恒定基线低 12.5pt。
_WEAK = [
    (10.5, 10.2), (10.5, 9.8), (10.5, 10.2),
    (10.5, 9.8), (10.5, 10.2), (10.5, 9.8),
    (9.5, 9.8), (9.5, 9.8),
]


def test_direction_diagnostics_rates_against_constant_baseline(tmp_path, monkeypatch):
    _seed(tmp_path / "weak.db", monkeypatch, _WEAK)

    result = ndl.stats(days=7)
    diag = result["direction_diagnostics"]

    assert result["direction_hit_rate_pct"] == 62.5
    assert diag["effective_days"] == 8
    assert diag["covered"] == 8
    assert diag["coverage_pct"] == 100.0
    assert diag["always_up_hit_rate_pct"] == 75.0
    assert diag["always_down_hit_rate_pct"] == 25.0
    assert diag["baseline_hit_rate_pct"] == 75.0
    assert diag["direction_hit_rate_pct"] == 62.5
    assert diag["edge_vs_baseline_pct"] == -12.5
    assert "弱于恒定基线" in diag["verdict"]


def test_direction_diagnostics_admits_real_edge(tmp_path, monkeypatch):
    """全部方向判对时才能给出「优于恒定基线」的结论。"""
    perfect = [(10.5, 10.2)] * 6 + [(9.5, 9.8)] * 2
    _seed(tmp_path / "perfect.db", monkeypatch, perfect)

    diag = ndl.stats(days=7)["direction_diagnostics"]

    assert diag["direction_hit_rate_pct"] == 100.0
    assert diag["baseline_hit_rate_pct"] == 75.0
    assert diag["edge_vs_baseline_pct"] == 25.0
    assert "优于恒定基线" in diag["verdict"]


def test_direction_diagnostics_excludes_flat_noise(tmp_path, monkeypatch):
    """|真实变动| < 0.2% 的平盘日不计入有效方向日，也不污染基线分母。"""
    rows = _WEAK + [(10.01, 10.01)]
    _seed(tmp_path / "flat.db", monkeypatch, rows)

    diag = ndl.stats(days=7)["direction_diagnostics"]

    assert diag["effective_days"] == 8
    assert diag["covered"] == 8
    assert diag["baseline_hit_rate_pct"] == 75.0
    assert diag["direction_hit_rate_pct"] == 62.5


def test_empty_ledger_returns_full_diagnostics_contract(tmp_path, monkeypatch):
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "empty.db"))

    diag = ndl.stats(days=7)["direction_diagnostics"]

    assert set(diag) >= {
        "effective_days", "covered", "coverage_pct",
        "always_up_hit_rate_pct", "always_down_hit_rate_pct", "baseline_hit_rate_pct",
        "direction_hit_rate_pct", "edge_vs_baseline_pct", "verdict", "note",
    }
    assert diag["effective_days"] == 0
    assert diag["edge_vs_baseline_pct"] is None
    assert "样本不足" in diag["verdict"]
