# -*- coding: utf-8 -*-
"""全市场量化雷达服务的离线契约测试。"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from src.services.market_quant_service import (
    _build_snapshot_from_warehouse,
    _prediction_eligible,
    slice_market_quant_snapshot,
)


def _build_warehouse(path: Path) -> tuple[date, date]:
    import duckdb

    rng = np.random.default_rng(12)
    codes = [f"60{i:04d}" for i in range(1, 25)]
    full_days = pd.bdate_range("2025-01-02", periods=75)
    rows = []
    for stock_index, code in enumerate(codes):
        drift = 0.0004 + stock_index * 0.00003
        returns = rng.normal(drift, 0.018, len(full_days))
        close = 12.0 * np.cumprod(1.0 + returns)
        previous = np.r_[close[0] / (1.0 + returns[0]), close[:-1]]
        open_price = previous * (1.0 + rng.normal(0.0, 0.004, len(full_days)))
        high = np.maximum(open_price, close) * (1.0 + rng.uniform(0.002, 0.025, len(full_days)))
        low = np.minimum(open_price, close) * (1.0 - rng.uniform(0.002, 0.022, len(full_days)))
        volume = rng.uniform(2e6, 2e7, len(full_days))
        amount = volume * close
        pct_chg = (close / previous - 1.0) * 100.0
        series = pd.Series(close)
        ma5 = series.rolling(5, min_periods=3).mean().to_numpy()
        ma10 = series.rolling(10, min_periods=5).mean().to_numpy()
        ma20 = series.rolling(20, min_periods=10).mean().to_numpy()
        volume_ratio = pd.Series(volume) / pd.Series(volume).shift(1).rolling(5, min_periods=3).mean()
        for index, day in enumerate(full_days):
            rows.append(
                (
                    code,
                    day.date(),
                    float(open_price[index]),
                    float(high[index]),
                    float(low[index]),
                    float(close[index]),
                    float(volume[index]),
                    float(amount[index]),
                    float(pct_chg[index]),
                    float(ma5[index]),
                    float(ma10[index]),
                    float(ma20[index]),
                    float(volume_ratio.iloc[index]) if pd.notna(volume_ratio.iloc[index]) else 1.0,
                    float(rng.uniform(1.0, 8.0)),
                )
            )

    partial_start = full_days[-1] + pd.Timedelta(days=1)
    partial_days = pd.bdate_range(partial_start, periods=2)
    for day in partial_days:
        for code in codes[:2]:
            rows.append(
                (
                    code,
                    day.date(),
                    close[0],
                    close[0] * 1.02,
                    close[0] * 0.98,
                    close[0],
                    1e7,
                    close[0] * 1e7,
                    1.0,
                    close[0],
                    close[0],
                    close[0],
                    1.0,
                    3.0,
                )
            )

    connection = duckdb.connect(str(path))
    connection.execute(
        """
        CREATE TABLE daily_bars (
            code VARCHAR,
            trade_date DATE,
            open DOUBLE,
            high DOUBLE,
            low DOUBLE,
            close DOUBLE,
            volume DOUBLE,
            amount DOUBLE,
            pct_chg DOUBLE,
            ma5 DOUBLE,
            ma10 DOUBLE,
            ma20 DOUBLE,
            volume_ratio DOUBLE,
            turnover_rate DOUBLE
        )
        """
    )
    connection.executemany(
        "INSERT INTO daily_bars VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    connection.close()
    return full_days[-1].date(), partial_days[-1].date()


def test_market_quant_snapshot_uses_complete_trade_date_and_builds_rankings(tmp_path: Path) -> None:
    warehouse = tmp_path / "warehouse.duckdb"
    full_date, partial_date = _build_warehouse(warehouse)

    snapshot = _build_snapshot_from_warehouse(
        warehouse_path=warehouse,
        rank_pool=4,
        min_history_days=30,
        max_training_samples=5000,
        lookback_days=180,
        target_touch_pct=1.0,
    )

    assert snapshot["success"] is True
    assert snapshot["trade_date"] == full_date.isoformat()
    assert snapshot["trade_date"] != partial_date.isoformat()
    assert snapshot["universe_size"] == 24
    assert snapshot["market"]["up_count"] + snapshot["market"]["down_count"] > 0
    assert snapshot["model"]["target"] == "next_day_high_return_pct>=1.00%"
    assert snapshot["model"]["training_samples"] > 500
    assert len(snapshot["universe"]) == 24

    expected_keys = {
        "overnight_value",
        "next_day_probability",
        "pct_change",
        "volume",
        "amplitude",
    }
    assert set(snapshot["rankings"]) == expected_keys
    for rows in snapshot["rankings"].values():
        assert len(rows) == 4
        for stock in rows:
            assert 0.0 <= stock["next_day_probability_pct"] <= 100.0
            assert len(stock["price_history"]) >= 20
            assert stock["risk_level"] in {"低", "中", "高"}

    probabilities = [
        row["next_day_probability_pct"]
        for row in snapshot["rankings"]["next_day_probability"]
    ]
    assert probabilities == sorted(probabilities, reverse=True)
    amplitudes = [
        row["amplitude_pct"]
        for row in snapshot["rankings"]["amplitude"]
    ]
    assert amplitudes == sorted(amplitudes, reverse=True)

    sliced = slice_market_quant_snapshot(snapshot, top_n=2)
    assert sliced["top_n"] == 2
    assert "universe" not in sliced
    assert all(len(rows) == 2 for rows in sliced["rankings"].values())

    prices = sorted(
        row["close"]
        for row in snapshot["universe"]
        if row.get("close") is not None
    )
    min_price = prices[len(prices) // 3]
    max_price = prices[(len(prices) * 2) // 3]
    price_sliced = slice_market_quant_snapshot(
        snapshot,
        top_n=3,
        min_price=min_price,
        max_price=max_price,
    )
    assert price_sliced["price_filter"]["matched"] > 0
    for rows in price_sliced["rankings"].values():
        assert all(min_price <= row["close"] <= max_price for row in rows)


def test_prediction_eligible_filters_new_and_illiquid_names() -> None:
    frame = pd.DataFrame(
        [
            {"code": "600001", "name": "正常股票", "amount": 100_000_000, "close": 10.0},
            {"code": "600002", "name": "N新股", "amount": 100_000_000, "close": 10.0},
            {"code": "600003", "name": "C次新", "amount": 100_000_000, "close": 10.0},
            {"code": "600004", "name": "ST风险", "amount": 100_000_000, "close": 10.0},
            {"code": "600005", "name": "低流动", "amount": 1_000_000, "close": 10.0},
        ]
    )
    eligible = _prediction_eligible(frame)
    assert eligible["code"].tolist() == ["600001"]
