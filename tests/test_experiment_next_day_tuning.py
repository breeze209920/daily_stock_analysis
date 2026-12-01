# -*- coding: utf-8 -*-
"""``scripts/experiment_next_day_tuning.py`` 样本装载回归。

背景（2026-11-01 全量复算）：``--ledger`` 只做了文件存在性检查，真正读库走
``next_day_ledger._connect()`` 的默认路径 / 环境变量，指定别的库时仍静默读本地旧台账
（实测 33MB 生产副本被读成 4.7MB 旧库，样本数从 62,152 掉到 6,710）。
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "experiment_next_day_tuning.py"

_spec = importlib.util.spec_from_file_location("experiment_next_day_tuning", SCRIPT)
tuning = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tuning)

from src.services.kronos import next_day_ledger as ledger


def _seed(path: Path, count: int) -> None:
    """在指定台账里写 ``count`` 条已核对（actual 齐全）的 engine 样本。"""
    os.environ["KRONOS_NEXT_DAY_LEDGER_PATH"] = str(path)
    conn = ledger._connect()
    try:
        for i in range(count):
            code = f"60000{i}"
            conn.execute(
                "INSERT OR REPLACE INTO next_day_forecasts ("
                "stock_code, stock_name, as_of_date, target_date, predicted_at, market,"
                "anchor_close, shrink_k, pred_open, pred_high, pred_low, pred_close,"
                "actual_open, actual_high, actual_low, actual_close, engine_tier, created_at"
                ") VALUES (?, ?, ?, ?, ?, 'cn', ?, 1.0, ?, ?, ?, ?, ?, ?, ?, ?, 'engine', ?)",
                (
                    code, code, "2026-10-29", "2026-10-30", "2026-10-29T15:00:00",
                    10.0, 10.0, 10.2, 9.8, 10.0,
                    10.0, 10.2, 9.8, 10.0, "2026-10-29T15:00:00",
                ),
            )
        conn.commit()
    finally:
        conn.close()


def test_load_samples_reads_the_ledger_it_is_given(monkeypatch, tmp_path):
    """``db_path`` 必须决定读哪个库，不能被环境里的另一个台账覆盖。"""
    from datetime import date

    from src.services.kronos import next_day_ledger as ledger_mod

    # 全局核查 2026-12-01：load_samples 按 _today() 计算 30 天窗口，真实
    # 日期越过夹具 as_of（2026-10-29）+30 天后样本全部落窗口外。冻结窗口。
    monkeypatch.setattr(ledger_mod, "_today", lambda: date(2026, 11, 1))
    prod_like = tmp_path / "prod.db"
    local_stale = tmp_path / "local.db"
    _seed(prod_like, 2)
    _seed(local_stale, 1)

    # 环境变量指向「另一个」库：旧实现会读到 1 行，修复后应读到传入的 2 行
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(local_stale))
    samples, counts = tuning.load_samples(
        prod_like, days=30, limit=100, tier="engine", keep_anomaly=False
    )

    assert counts["rows"] == 2
    assert counts["kept"] == 2
    assert {s["tier"] for s in samples} == {"engine"}


def test_load_samples_restores_ambient_env(monkeypatch, tmp_path):
    """装载结束后必须把环境变量还原，避免影响同进程里的其它读取。"""
    ambient = tmp_path / "ambient.db"
    other = tmp_path / "other.db"
    _seed(ambient, 1)
    _seed(other, 1)

    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(ambient))
    tuning.load_samples(other, days=30, limit=100, tier="engine", keep_anomaly=False)
    assert os.environ["KRONOS_NEXT_DAY_LEDGER_PATH"] == str(ambient)
