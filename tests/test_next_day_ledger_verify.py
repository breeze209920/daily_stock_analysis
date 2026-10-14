# -*- coding: utf-8 -*-
"""次日预测台账「回填 / 回测前置检查」回归测试（2026-10-14 修复）。

覆盖：
- ``verify_pending`` 分页**扫完**所有待核对行（不再只扫最近 limit 条），最老优先；
- 无法核对的行（仓库无 bar）不阻塞其它行；
- ``run_daily_backtest`` 在仓库当日日线未刷新时**延后**且不写 ``last_backtest_date``；
- 仓库已刷新时正常回填并标记当日已跑。
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from src.services.kronos import next_day_ledger as ledger


def _use_tmp_ledger(monkeypatch, tmp_path):
    path = tmp_path / "ledger.db"
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(path))
    return path


def _insert(conn, code: str, as_of: str, target: str, pred_close: float = 10.0) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO next_day_forecasts ("
        "stock_code, stock_name, as_of_date, target_date, predicted_at, market,"
        "anchor_close, shrink_k, pred_open, pred_high, pred_low, pred_close, created_at"
        ") VALUES (?, ?, ?, ?, ?, 'cn', ?, 1.0, ?, ?, ?, ?, ?)",
        (code, code, as_of, target, f"{as_of}T15:00:00", 10.0, 10.0, 10.2, 9.8, pred_close,
         f"{as_of}T15:00:00"),
    )


def _fixed_actual(code, day):
    return {"open": 10.0, "high": 10.2, "low": 9.8, "close": 10.0}


def test_verify_pending_scans_all_rows_ignoring_page_size(monkeypatch, tmp_path):
    _use_tmp_ledger(monkeypatch, tmp_path)
    monkeypatch.setattr(ledger, "_load_actual", _fixed_actual)
    conn = ledger._connect()
    try:
        for i in range(7):
            _insert(conn, f"60000{i}", "2026-10-12", f"2026-10-1{i % 6 + 1}")
        conn.commit()
    finally:
        conn.close()

    # 页大小 2：旧实现只会回填 2 条（且只取最近的目标日），新实现必须扫完全部 7 条
    assert ledger.verify_pending(limit=2) == 7
    # 幂等：已核对的行不会二次改写
    assert ledger.verify_pending(limit=2) == 0


def test_verify_pending_unresolvable_row_does_not_block_others(monkeypatch, tmp_path):
    _use_tmp_ledger(monkeypatch, tmp_path)

    def _maybe_actual(code, day):
        return None if code == "000001" else _fixed_actual(code, day)

    monkeypatch.setattr(ledger, "_load_actual", _maybe_actual)
    conn = ledger._connect()
    try:
        _insert(conn, "000001", "2026-10-12", "2026-10-13")   # 仓库无 bar → 永远核不了
        _insert(conn, "600519", "2026-10-12", "2026-10-13")
        _insert(conn, "600519", "2026-10-13", "2026-10-14")
        conn.commit()
    finally:
        conn.close()

    assert ledger.verify_pending(limit=1) == 2  # 只跳过核不了的那条
    rows = ledger.list_recent(days=30, limit=50)
    pending = [r for r in rows if r.get("actual_close") is None]
    assert [r["stock_code"] for r in pending] == ["000001"]


def test_run_daily_backtest_defers_when_warehouse_not_refreshed(monkeypatch, tmp_path):
    _use_tmp_ledger(monkeypatch, tmp_path)
    monkeypatch.setattr(ledger, "_load_actual", _fixed_actual)
    monkeypatch.setattr(ledger, "latest_closed_session", lambda: "2026-10-14")
    monkeypatch.setattr(ledger, "warehouse_bar_count", lambda day: 0)  # 当日 bar 还没刷新
    conn = ledger._connect()
    try:
        _insert(conn, "600623", "2026-10-13", "2026-10-14")
        conn.commit()
    finally:
        conn.close()

    out = ledger.run_daily_backtest(export=False)
    assert out["deferred"] is True
    assert out["reason"] == "warehouse_not_refreshed"
    assert out["bar_count"] == 0
    # 延后 → 不标记当日已跑，调度下一轮还会重试
    assert ledger._meta_get("last_backtest_date") is None
    # 也确认真的一条都没回填
    assert [r for r in ledger.list_recent(days=30, limit=50) if r.get("actual_close") is None]


def test_run_daily_backtest_runs_and_marks_day_when_refreshed(monkeypatch, tmp_path):
    _use_tmp_ledger(monkeypatch, tmp_path)
    monkeypatch.setattr(ledger, "_load_actual", _fixed_actual)
    monkeypatch.setattr(ledger, "latest_closed_session", lambda: "2026-10-14")
    monkeypatch.setattr(ledger, "warehouse_bar_count", lambda day: 5000)
    conn = ledger._connect()
    try:
        _insert(conn, "600623", "2026-10-13", "2026-10-14")
        conn.commit()
    finally:
        conn.close()

    out = ledger.run_daily_backtest(export=False)
    assert out.get("deferred") is not True
    assert out["filled"] == 1
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    assert ledger._meta_get("last_backtest_date") == today


# ---------------- 时间倒挂护栏 ----------------
def _summary(close: float = 10.0) -> dict:
    return {
        "last_close": 10.0, "next_day_open": 10.0, "next_day_high": 10.2,
        "next_day_low": 9.8, "next_day_close": close,
    }


def test_record_forecast_rejects_target_before_write_day(monkeypatch, tmp_path):
    """台账只记「下一交易日预测」：目标日早于写入当日的一律拒写。

    对应复盘里那 3 条 `target=2026-10-09 / predicted_at=2026-10-11` 的倒挂行。
    """
    _use_tmp_ledger(monkeypatch, tmp_path)
    monkeypatch.setattr(ledger, "_load_actual", _fixed_actual)

    # 目标日(10-09) 早于写入日(10-11) → 拒写，且台账里不留痕迹
    assert ledger.record_forecast(
        stock_code="600623", stock_name="华谊集团",
        as_of_date="2026-10-08", target_date="2026-10-09",
        summary=_summary(), market="cn", now="2026-10-11",
    ) is False
    assert ledger.list_recent(days=30, limit=10) == []

    # 目标日 == 写入日（盘前预测当日）→ 允许
    assert ledger.record_forecast(
        stock_code="600623", stock_name="华谊集团",
        as_of_date="2026-10-12", target_date="2026-10-13",
        summary=_summary(), market="cn", now="2026-10-13",
    ) is True

    # 目标日晚于写入日（常规次日预测）→ 允许
    assert ledger.record_forecast(
        stock_code="600624", stock_name="测试标的",
        as_of_date="2026-10-13", target_date="2026-10-14",
        summary=_summary(), market="cn", now="2026-10-13",
    ) is True
