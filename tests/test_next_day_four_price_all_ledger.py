# -*- coding: utf-8 -*-
"""「全量次日四价 → 预测台账」的回归。

动机：公共池的 `get_stock_snapshot_readonly()` 读的就是这张台账（池内行情 + 最近一次次日四价），
而此前只有候选池/面板跑过的票才有台账行——2026-10-16 线上实测目标日只覆盖 2495/5360，
于是「任意个股的下一交易日四价」在池快照里是空的。这里锁住补齐后的三条契约：
① 每只一行、口径如实（engine、raw 与展示值同源、不反推“模型原始价”）；
② 幂等（重复写不覆盖已有行）；
③ 只有全量运行才写台账，且批量落库不逐只触发锚点日回填。
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

import pytest

from src.services.quant import next_day_four_price_all as fp_all


@pytest.fixture()
def ledger_path(tmp_path, monkeypatch):
    path = tmp_path / "ledger.db"
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(path))
    monkeypatch.delenv("KRONOS_NEXT_DAY_LEDGER_DISABLE_WRITE", raising=False)
    return path


def _future_target(days: int = 3) -> str:
    """台账有「目标日不得早于写入日」的护栏：测试用未来日，避免被护栏拒绝。"""
    return (date.today() + timedelta(days=days)).isoformat()


def _items(target: str, *, as_of: str = "2026-10-16") -> dict:
    return {
        "600000": {
            "code": "600000", "name": "浦发银行",
            "open": 8.26, "high": 8.36, "low": 8.23, "close": 8.32, "prev_close": 8.26,
            "model_raw_close": 8.317, "source": "engine",
            "as_of_date": as_of, "target_date": target,
        },
        "002926": {
            "code": "002926", "name": "华西证券",
            "open": 8.27, "high": 8.30, "low": 8.18, "close": 8.23, "prev_close": 8.26,
            "model_raw_close": 8.229, "source": "engine",
            "as_of_date": as_of, "target_date": target,
        },
    }


def _rows(path) -> list:
    if not path.exists():
        return []
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        try:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM next_day_forecasts ORDER BY stock_code").fetchall()]
        except sqlite3.OperationalError:      # 尚未落过任何台账行
            return []
    finally:
        conn.close()


def test_records_one_row_per_code_with_honest_caliber(ledger_path):
    stats = fp_all.record_items_to_ledger(_items(_future_target()))

    assert stats == {"written": 2, "skipped": 0, "total": 2}
    rows = {r["stock_code"]: r for r in _rows(ledger_path)}
    assert set(rows) == {"600000", "002926"}
    row = rows["600000"]
    assert row["engine_tier"] == "engine"
    assert (row["pred_open"], row["pred_high"], row["pred_low"], row["pred_close"]) == (
        8.26, 8.36, 8.23, 8.32)
    # 诚实口径：raw 与展示值同源，绝不按收缩系数反推一个不存在的“模型原始价”
    assert (row["raw_open"], row["raw_high"], row["raw_low"], row["raw_close"]) == (
        8.26, 8.36, 8.23, 8.32)
    assert row["model_raw_close"] == pytest.approx(8.317)
    assert row["anchor_close"] == pytest.approx(8.26)


def test_recording_is_idempotent(ledger_path):
    target = _future_target()
    first = fp_all.record_items_to_ledger(_items(target))
    second = fp_all.record_items_to_ledger(_items(target))

    assert first["written"] == 2
    assert second == {"written": 0, "skipped": 2, "total": 2}
    assert len(_rows(ledger_path)) == 2


def test_ledger_guard_rejects_past_target(ledger_path):
    """回溯行不该进台账（会污染精度统计）——护栏在台账层，这里确认全量写入也受它约束。"""
    past = (date.today() - timedelta(days=1)).isoformat()
    stats = fp_all.record_items_to_ledger(_items(past))
    assert stats["written"] == 0
    assert stats["skipped"] == 2


def test_build_all_records_only_on_full_runs(ledger_path, monkeypatch, tmp_path):
    """盘中小样本冒烟跑不该写台账（锚点未收盘）；全量运行才写。"""
    from src.services.quant import jiayi_composite_score as jcs

    target = _future_target()
    universe = {"600000": {"name": "浦发银行"}, "002926": {"name": "华西证券"}}
    pred = {"open": 8.26, "high": 8.36, "low": 8.23, "close": 8.32, "prev_close": 8.26,
            "model_raw_close": 8.317, "source": "engine",
            "as_of_date": "2026-10-16", "target_date": target}
    monkeypatch.setattr(jcs, "_load_quant_universe", lambda: universe)
    monkeypatch.setattr(jcs, "predict_ohlc", lambda code, tier="engine", preset_df=None: dict(pred))
    # 本用例只验证「全量才写」，时段闸单独有用例覆盖；这里固定为「收盘后」
    monkeypatch.setattr(fp_all, "_ledger_write_window_ok", lambda now=None: True)

    out = tmp_path / "four_price.json"
    partial = fp_all.build_all(["600000"], out_path=str(out), record_ledger=None)
    assert partial["ledger"] == {}
    assert _rows(ledger_path) == []

    full = fp_all.build_all(out_path=str(out), record_ledger=None)
    assert full["count"] == 2
    assert full["ledger"]["written"] == 2
    assert {r["stock_code"] for r in _rows(ledger_path)} == {"600000", "002926"}

    # 显式关掉（回滚路径）也不该写
    again = fp_all.build_all(out_path=str(out), record_ledger=False)
    assert again["ledger"] == {}


def test_full_run_inside_trading_session_does_not_write_ledger(ledger_path, monkeypatch, tmp_path):
    """时段闸：盘中（锚点未收盘）的全量跑只写文件、不写台账。

    理由：台账对 (code,target_date) 幂等（INSERT OR IGNORE，只留第一次），
    盘中写进去的次日预测会**挡住**当天收盘后那份正确的值——当晚 20:30 的 cron 也盖不回去。
    """

    from src.services.quant import jiayi_composite_score as jcs

    target = _future_target()
    pred = {"open": 8.26, "high": 8.36, "low": 8.23, "close": 8.32, "prev_close": 8.26,
            "source": "engine", "as_of_date": "2026-10-16", "target_date": target}
    monkeypatch.setattr(jcs, "_load_quant_universe", lambda: {"600000": {"name": "浦发银行"}})
    monkeypatch.setattr(jcs, "predict_ohlc", lambda code, tier="engine", preset_df=None: dict(pred))
    out = tmp_path / "four_price.json"

    # 盘中：自动路径被闸住
    monkeypatch.setattr(fp_all, "_ledger_write_window_ok", lambda now=None: False)
    skipped = fp_all.build_all(out_path=str(out), record_ledger=None)
    assert skipped["ledger"] == {}
    assert _rows(ledger_path) == []

    # 显式强写（冒烟/补写）不受闸门限制
    forced = fp_all.build_all(out_path=str(out), record_ledger=True)
    assert forced["ledger"]["written"] == 1

    # 收盘后：自动路径正常写入
    monkeypatch.setattr(fp_all, "_ledger_write_window_ok", lambda now=None: True)
    ok = fp_all.build_all(out_path=str(out), record_ledger=None)
    assert ok["ledger"]["written"] == 0        # 同一 (code,target) 幂等，第二次不再写
    assert ok["ledger"]["skipped"] == 1
