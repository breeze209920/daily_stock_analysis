# -*- coding: utf-8 -*-
"""下一交易日台账：对比基准「面板四价优先」的口径测试。

留存在先、展示在后：同一 (标的, 目标日) 上完全可能是每夜全盘留存的 Tier 2 引擎行
先落库，评分快照的 Kronos 面板档后生成（且不覆盖旧行）。此前界面显示面板四价、
偏离却按引擎那轮算，同一行里两组数字互相矛盾。这里锁定新口径：基准一律取面板
四价（``base_*`` / ``base_source=panel``，偏离、定级、统计、CSV 同源），拿不到
面板档的标的才退回本行留存口径。
"""
from __future__ import annotations

from datetime import date

from src.services.kronos import next_day_ledger as ndl
from src.services.quant import next_day_fusion_ledger as fusion_ledger

TARGET = "2026-10-13"


def _record(
    *,
    code: str,
    anchor: float,
    ohlc: tuple[float, float, float, float],
    engine_tier: str,
) -> None:
    open_, high, low, close = ohlc
    assert ndl.record_forecast(
        stock_code=code,
        stock_name=code,
        as_of_date=date.today(),
        target_date=TARGET,
        market="cn",
        engine_tier=engine_tier,
        # 写入日按目标日注入：本用例写的是固定历史样本（TARGET=2026-10-13），
        # 不能触发「时间倒挂护栏」（目标日不得早于写入当日）。
        now=TARGET,
        summary={
            "last_close": anchor,
            "next_day_open": open_,
            "next_day_high": high,
            "next_day_low": low,
            "next_day_close": close,
        },
    )


def _write_actual(code: str, ohlc: dict) -> None:
    conn = ndl._connect()
    try:
        conn.execute(
            "UPDATE next_day_forecasts SET actual_open = ?, actual_high = ?, "
            "actual_low = ?, actual_close = ?, verified_at = ? "
            "WHERE stock_code = ? AND target_date = ?",
            (
                ohlc["open"], ohlc["high"], ohlc["low"], ohlc["close"],
                date.today().isoformat(), code, TARGET,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def _record_panel(code: str) -> None:
    assert fusion_ledger.record_fusion(
        stock_code=code,
        stock_name=code,
        prediction={
            "as_of_date": date.today().isoformat(),
            "target_date": TARGET,
            "open": 8.85, "high": 8.95, "low": 8.73, "close": 8.90,
            "source": "panel",
        },
    )


def test_baseline_prefers_panel_over_the_recorded_engine_row(tmp_path, monkeypatch):
    """引擎行先落库、面板档后生成：基准与偏离改按面板四价算。"""
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("KRONOS_NEXT_DAY_FUSION_LEDGER_PATH", str(tmp_path / "fusion.db"))

    # 每夜全盘留存：Tier 2 引擎先写进来（锚点 8.81）
    _record(code="600623", anchor=8.81, ohlc=(8.79, 8.85, 8.57, 8.71), engine_tier="engine")
    # 评分快照的面板档后生成（同一目标日，不覆盖上面那行）
    _record_panel("600623")
    _write_actual("600623", {"open": 8.80, "high": 9.12, "low": 8.70, "close": 8.95})

    row = ndl.list_recent(days=7, code="600623")[0]

    # 基准 = 面板四价；留存列一字不改，供逐层归因
    assert row["base_source"] == "panel"
    assert (row["base_open"], row["base_high"], row["base_low"], row["base_close"]) == (
        8.85, 8.95, 8.73, 8.90,
    )
    assert (row["pred_open"], row["pred_high"], row["pred_low"], row["pred_close"]) == (
        8.79, 8.85, 8.57, 8.71,
    )
    assert row["engine_tier"] == "engine"

    # 偏离/定级按基准口径：面板收 8.90 vs 实际 8.95 → -0.56%（引擎那轮是 -2.68%）
    assert row["dev_close_pct"] == -0.559
    assert row["dev_close_abs"] == -0.05
    assert row["grade"] == "精准"
    assert row["max_dev_field"] == "最高"  # 面板最高 8.95 vs 实际 9.12 → -1.86%


def test_baseline_falls_back_to_the_recorded_leg_without_a_panel(tmp_path, monkeypatch):
    """没有面板档（未入选评分池）时保持原口径：base_* = 本行留存四价。"""
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("KRONOS_NEXT_DAY_FUSION_LEDGER_PATH", str(tmp_path / "fusion.db"))

    _record(code="600623", anchor=8.81, ohlc=(8.85, 8.95, 8.73, 8.81), engine_tier="kronos")
    _write_actual("600623", {"open": 8.80, "high": 9.12, "low": 8.70, "close": 8.85})

    row = ndl.list_recent(days=7, code="600623")[0]

    assert row["base_source"] == "kronos"
    assert row["base_close"] == row["pred_close"] == 8.81
    assert row["display_close"] is None
    assert row["dev_close_pct"] == -0.452


def test_stats_and_csv_follow_the_baseline(tmp_path, monkeypatch):
    """汇总统计与 CSV 导出同样按基准口径，不再出现「表里面板、表头引擎」。"""
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("KRONOS_NEXT_DAY_FUSION_LEDGER_PATH", str(tmp_path / "fusion.db"))

    _record(code="600623", anchor=8.81, ohlc=(8.79, 8.85, 8.57, 8.71), engine_tier="engine")
    _record_panel("600623")
    _write_actual("600623", {"open": 8.80, "high": 9.12, "low": 8.70, "close": 8.95})

    result = ndl.stats(days=7, code="600623")
    # 面板收盘 8.90 vs 实际 8.95 → MAPE 0.559%（按引擎那轮会是 2.682%）
    assert result["mape_mean_pct"] == 0.559
    assert result["hit_rate_pct"] == 100.0
    assert result["grades"]["精准"] == 1

    csv_text = ndl.render_csv(days=7, code="600623")
    header, data_line = csv_text.splitlines()[0], csv_text.splitlines()[1]
    for column in ("base_open", "base_high", "base_low", "base_close", "base_source"):
        assert column in header
    assert ",panel," in data_line
