# -*- coding: utf-8 -*-
"""全市场量化雷达服务的离线契约测试。"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

from src.services.market_quant_service import (
    _apply_opportunity_standard,
    _build_snapshot_from_warehouse,
    _load_live_spot_snapshot,
    _prediction_eligible,
    _reset_market_quant_cache_for_tests,
    refresh_market_quant_snapshot,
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
        "strict_opportunity",
        "overnight_value",
        "next_day_probability",
        "pct_change",
        "volume",
        "amplitude",
    }
    assert set(snapshot["rankings"]) == expected_keys
    assert snapshot["data_standard"]["version"] == "market-data-standard-v1"
    assert snapshot["data_standard"]["quality_pass_count"] > 0
    assert snapshot["data_standard"]["strict_opportunity_count"] == sum(
        1 for row in snapshot["universe"] if row["strict_opportunity"]
    )
    for rows in snapshot["rankings"].values():
        assert len(rows) <= 4
        for stock in rows:
            assert 0.0 <= stock["next_day_probability_pct"] <= 100.0
            assert len(stock["price_history"]) >= 20
            assert stock["risk_level"] in {"低", "中", "高"}

    for stock in snapshot["rankings"]["strict_opportunity"]:
        assert stock["strict_opportunity"] is True
        assert stock["data_quality_score"] >= 80
        assert stock["hard_filter_reasons"] == []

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
    assert all(len(rows) <= 2 for rows in sliced["rankings"].values())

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


def test_live_spot_backfills_history_and_missing_trading_metrics(monkeypatch) -> None:
    spot = pd.DataFrame(
        [
            {
                "代码": "600001",
                "名称": "测试股票",
                "最新价": 10.5,
                "今开": 10.0,
                "最高": 10.6,
                "最低": 9.9,
                "昨收": 10.0,
                "涨跌幅": 5.0,
                "成交量": 150.0,
                "成交额": 1500.0,
            }
        ]
    )
    fake_akshare = SimpleNamespace(
        stock_zh_a_spot=lambda: spot,
        stock_zh_a_spot_em=lambda: pd.DataFrame(),
    )
    monkeypatch.setitem(sys.modules, "akshare", fake_akshare)
    monkeypatch.setattr(
        "src.services.market_quant_service._load_warehouse_latest_metrics",
        lambda: {
            "600001": {
                "history_count": 90,
                "avg_volume_5": 120.0,
                "last_turnover_rate": 2.0,
                "last_volume": 100.0,
            }
        },
    )

    result = _load_live_spot_snapshot(
        base_snapshot={
            "universe": [
                {
                    "code": "600001",
                    "name": "测试股票",
                    "ma5": 10.0,
                    "ma10": 9.9,
                    "ma20": 9.8,
                    "turnover_rate": 2.0,
                    "volume": 100.0,
                    "next_day_probability_pct": 70.0,
                    "next_day_value_score": 75.0,
                    "expected_return_pct": 1.2,
                    "expected_upside_pct": 3.0,
                    "expected_downside_pct": 2.0,
                }
            ]
        }
    )

    row = result.iloc[0]
    assert row["history_count"] == 90
    assert row["turnover_rate"] == 3.0
    assert row["volume_ratio"] == 1.25


def test_market_quant_refresh_updates_warehouse_before_model(monkeypatch) -> None:
    calls = []

    def warehouse_refresh():
        calls.append("warehouse")
        return {"attempted": True, "success": True}

    def compute_snapshot(*, warehouse_refresh=None):
        calls.append("model")
        assert warehouse_refresh == {"attempted": True, "success": True}
        return {"success": True, "trade_date": "2026-09-21"}

    monkeypatch.setattr(
        "src.services.market_quant_service._refresh_warehouse_if_needed",
        warehouse_refresh,
    )
    monkeypatch.setattr(
        "src.services.market_quant_service._prepare_interim_snapshot",
        lambda **_kwargs: None,
    )
    monkeypatch.setattr(
        "src.services.market_quant_service._compute_snapshot",
        compute_snapshot,
    )
    monkeypatch.setattr(
        "src.services.market_quant_service._save_snapshot",
        lambda _snapshot: None,
    )
    _reset_market_quant_cache_for_tests()
    try:
        result = refresh_market_quant_snapshot(
            force=True,
            async_refresh=False,
            refresh_warehouse=True,
        )
    finally:
        _reset_market_quant_cache_for_tests()

    assert result["success"] is True
    assert calls == ["warehouse", "model"]


def test_warehouse_refresh_is_skipped_when_already_current(monkeypatch) -> None:
    import src.services.market_quant_service as service

    monkeypatch.setattr(
        "scripts.build_daily_warehouse.warehouse_status",
        lambda: {
            "refresh_required": False,
            "latest_complete_date": "2026-09-21",
            "expected_trade_date": "2026-09-21",
        },
    )
    result = service._refresh_warehouse_if_needed()

    assert result["attempted"] is False
    assert result["success"] is True


def test_strict_opportunity_filters_low_quality_and_high_risk_names() -> None:
    frame = pd.DataFrame(
        [
            {
                "code": "600001",
                "name": "严格达标",
                "open": 10.0,
                "high": 10.4,
                "low": 9.9,
                "close": 10.3,
                "volume": 50_000_000,
                "amount": 500_000_000,
                "pct_chg": 2.0,
                "amplitude_pct": 4.0,
                "turnover_rate": 3.0,
                "volume_ratio": 1.3,
                "ma5": 10.1,
                "ma10": 9.9,
                "ma20": 9.7,
                "history_count": 90,
                "next_day_probability": 70.0,
                "expected_return_pct": 1.2,
                "risk_reward_ratio": 2.0,
                "trend_score": 72.0,
                "support_score": 68.0,
            },
            {
                "code": "600002",
                "name": "高风险",
                "open": 10.0,
                "high": 12.0,
                "low": 9.0,
                "close": 11.5,
                "volume": 1_000_000,
                "amount": 20_000_000,
                "pct_chg": 9.0,
                "amplitude_pct": 18.0,
                "turnover_rate": 20.0,
                "volume_ratio": 5.0,
                "ma5": 9.8,
                "ma10": 9.6,
                "ma20": 9.5,
                "history_count": 90,
                "next_day_probability": 54.0,
                "expected_return_pct": -0.3,
                "risk_reward_ratio": 0.7,
                "trend_score": 45.0,
                "support_score": 40.0,
            },
        ]
    )

    scored, standard = _apply_opportunity_standard(
        frame,
        latest_date=date.today() - timedelta(days=1),
        min_history_days=30,
    )

    good = scored[scored["code"] == "600001"].iloc[0]
    bad = scored[scored["code"] == "600002"].iloc[0]
    assert bool(good["strict_opportunity"]) is True
    assert good["opportunity_grade"] == "A严格机会"
    assert good["hard_filter_reasons"] == []
    assert bool(bad["strict_opportunity"]) is False
    assert bad["opportunity_grade"] == "C不入选"
    assert "振幅过大" in bad["hard_filter_reasons"]
    assert "成交额不足" in bad["hard_filter_reasons"]
    assert standard["strict_opportunity_count"] == 1
    assert standard["rejected_reasons"]["振幅过大"] == 1


def test_strict_opportunity_rejects_unverifiable_shifted_turnover() -> None:
    frame = pd.DataFrame(
        [
            {
                "code": "600001",
                "name": "换手率错位",
                "open": 10.0,
                "high": 10.4,
                "low": 9.9,
                "close": 10.3,
                "volume": 50_000_000,
                "amount": 500_000_000,
                "pct_chg": 2.0,
                "amplitude_pct": 4.0,
                "turnover_rate": 1.3,
                "volume_ratio": 1.3,
                "ma5": 10.1,
                "ma10": 9.9,
                "ma20": 9.7,
                "history_count": 90,
                "next_day_probability": 70.0,
                "expected_return_pct": 1.2,
                "risk_reward_ratio": 2.0,
                "trend_score": 72.0,
                "support_score": 68.0,
            }
        ]
    )

    scored, standard = _apply_opportunity_standard(
        frame,
        latest_date=date.today() - timedelta(days=1),
        min_history_days=30,
    )

    row = scored.iloc[0]
    assert bool(row["strict_opportunity"]) is False
    assert "turnover_rate" in row["missing_fields"]
    assert "换手率过低" in row["hard_filter_reasons"]
    assert standard["strict_opportunity_count"] == 0


def test_strict_opportunity_rejects_stale_stock_rows() -> None:
    frame = pd.DataFrame(
        [
            {
                "code": "600001",
                "name": "过期样本",
                "trade_date": date.today() - timedelta(days=5),
                "open": 10.0,
                "high": 10.4,
                "low": 9.9,
                "close": 10.3,
                "volume": 50_000_000,
                "amount": 500_000_000,
                "pct_chg": 2.0,
                "amplitude_pct": 4.0,
                "turnover_rate": 3.0,
                "volume_ratio": 1.3,
                "ma5": 10.1,
                "ma10": 9.9,
                "ma20": 9.7,
                "history_count": 90,
                "next_day_probability": 70.0,
                "expected_return_pct": 1.2,
                "risk_reward_ratio": 2.0,
                "trend_score": 72.0,
                "support_score": 68.0,
            }
        ]
    )

    scored, standard = _apply_opportunity_standard(
        frame,
        latest_date=date.today() - timedelta(days=1),
        min_history_days=30,
    )

    row = scored.iloc[0]
    assert bool(row["strict_opportunity"]) is False
    assert row["data_quality_status"] == "fail"
    assert "freshness" in row["missing_fields"]
    assert "数据过期" in row["hard_filter_reasons"]
    assert standard["strict_opportunity_count"] == 0


def _strict_opportunity_row(**overrides):
    row = {
        "code": "600001",
        "name": "严格达标",
        "open": 10.0,
        "high": 10.4,
        "low": 9.9,
        "close": 10.3,
        "volume": 50_000_000,
        "amount": 500_000_000,
        "pct_chg": 2.0,
        "amplitude_pct": 4.0,
        "turnover_rate": 3.0,
        "volume_ratio": 1.3,
        "ma5": 10.1,
        "ma10": 9.9,
        "ma20": 9.7,
        "history_count": 90,
        "next_day_probability": 70.0,
        "expected_return_pct": 1.2,
        "risk_reward_ratio": 2.0,
        "market_breadth": 0.5,
        "trend_score": 72.0,
        "support_score": 68.0,
    }
    row.update(overrides)
    return row


def test_strict_opportunity_rejects_panic_market_breadth() -> None:
    scored, standard = _apply_opportunity_standard(
        pd.DataFrame([_strict_opportunity_row(market_breadth=0.20)]),
        latest_date=date.today() - timedelta(days=1),
        min_history_days=30,
    )

    row = scored.iloc[0]
    assert bool(row["strict_opportunity"]) is False
    assert "市场宽度不足" in row["hard_filter_reasons"]
    assert standard["strict_opportunity_count"] == 0


def test_strict_opportunity_requires_adequate_risk_reward() -> None:
    scored, standard = _apply_opportunity_standard(
        pd.DataFrame([_strict_opportunity_row(risk_reward_ratio=1.30)]),
        latest_date=date.today() - timedelta(days=1),
        min_history_days=30,
    )

    row = scored.iloc[0]
    assert bool(row["strict_opportunity"]) is False
    assert "盈亏比不足" in row["hard_filter_reasons"]
    assert standard["strict_opportunity_count"] == 0
