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


def test_alias_prefixed_code_does_not_write_a_second_row(monkeypatch, tmp_path):
    """前缀码与裸码指向同一标的时，同目标日只留一行（2026-10-29 线上核对）。

    线上每天都有 `000001`（engine 档）与 `SH000001`（kronos 档，stock_name=平安银行）
    两条同锚点记录，虚增台账行数并污染 engine_tier 分层统计。
    """
    _use_tmp_ledger(monkeypatch, tmp_path)
    monkeypatch.setattr(ledger, "_load_actual", _fixed_actual)

    assert ledger.record_forecast(
        stock_code="000001", stock_name="平安银行",
        as_of_date="2026-10-28", target_date="2026-10-29",
        summary=_summary(), market="cn", engine_tier="engine",
        verify_on_record=False, now="2026-10-28",
    ) is True

    # 同锚点、同目标日的前缀码 → 命中别名护栏，不再单独占一行
    assert ledger.record_forecast(
        stock_code="SH000001", stock_name="平安银行",
        as_of_date="2026-10-28", target_date="2026-10-29",
        summary=_summary(), market="cn", engine_tier="kronos",
        verify_on_record=False, now="2026-10-28",
    ) is False

    conn = ledger._connect()
    try:
        rows = conn.execute(
            "SELECT stock_code FROM next_day_forecasts WHERE target_date = '2026-10-29'"
        ).fetchall()
    finally:
        conn.close()
    assert [r["stock_code"] for r in rows] == ["000001"]


def test_alias_guard_keeps_genuine_index_row(monkeypatch, tmp_path):
    """真正的指数行锚点与个股不同，不应被别名护栏误杀。"""
    _use_tmp_ledger(monkeypatch, tmp_path)
    monkeypatch.setattr(ledger, "_load_actual", _fixed_actual)

    index_summary = dict(_summary())
    index_summary["last_close"] = 3300.0

    assert ledger.record_forecast(
        stock_code="SH000001", stock_name="上证指数",
        as_of_date="2026-10-28", target_date="2026-10-29",
        summary=index_summary, market="cn", engine_tier="engine",
        verify_on_record=False, now="2026-10-28",
    ) is True


def test_pred_direction_is_written(monkeypatch, tmp_path):
    """pred_direction 此前是恒为空的孤列，现在按 pred_close 相对锚点写入。"""
    _use_tmp_ledger(monkeypatch, tmp_path)
    monkeypatch.setattr(ledger, "_load_actual", _fixed_actual)

    cases = [("600001", 10.5, "up"), ("600002", 9.5, "down"), ("600003", 10.0, "flat")]
    for code, close, _ in cases:
        assert ledger.record_forecast(
            stock_code=code, stock_name=code,
            as_of_date="2026-10-28", target_date="2026-10-29",
            summary=_summary(close=close), market="cn",
            verify_on_record=False, now="2026-10-28",
        ) is True

    conn = ledger._connect()
    try:
        got = {
            r["stock_code"]: r["pred_direction"]
            for r in conn.execute("SELECT stock_code, pred_direction FROM next_day_forecasts")
        }
    finally:
        conn.close()
    assert got == {code: expected for code, _, expected in cases}


def test_verify_marks_large_deviation_as_quality_issue(monkeypatch, tmp_path):
    """偏离 >25% 的行自动标记「价格连续性异常」，避免把除权当成预测失败。"""
    _use_tmp_ledger(monkeypatch, tmp_path)

    # 预测 10.0，实际 6.0 → 偏离 +66.7%，属于除权/行情错位区间
    monkeypatch.setattr(
        ledger, "_load_actual",
        lambda code, day: {"open": 6.0, "high": 6.2, "low": 5.8, "close": 6.0},
    )
    # 本地仓库是否覆盖该日不可控，这里只验证核对路径本身，跳过停牌标记
    monkeypatch.setattr(ledger, "mark_unavailable", lambda **_: {"marked": 0, "restored": 0})
    conn = ledger._connect()
    try:
        _insert(conn, "688809", "2026-10-22", "2026-10-23", pred_close=10.0)
        conn.commit()
    finally:
        conn.close()

    assert ledger.verify_pending(limit=10) == 1
    conn = ledger._connect()
    try:
        row = conn.execute(
            "SELECT actual_quality_reason FROM next_day_forecasts WHERE stock_code = '688809'"
        ).fetchone()
    finally:
        conn.close()
    assert row["actual_quality_reason"] == ledger._ACTUAL_DEVIATION_REASON


def test_grade_row_treats_flat_forecast_as_neutral(monkeypatch):
    """D1b：预测收盘≈昨收（锚点优先）时不做方向判断，不把真实单边日判成「方向反转」。"""
    monkeypatch.setenv("KRONOS_NEXT_DAY_GRADE_FLAT_PCT", "0.05")
    row = {
        "anchor_close": 10.0,
        "actual_close": 10.30,       # 实际上涨 3%
        "pred_close": 10.0,          # 预测持平（anchor 模式）
        "dev_close_pct": (10.0 - 10.30) / 10.30 * 100.0,
    }
    out = ledger.grade_row(row)

    assert out["direction_ok"] is None
    assert out["grade"] == "偏离"          # 只按 |偏离| 分档，不再因方向判错


def test_grade_row_still_flags_real_reversal(monkeypatch):
    """预测有明确方向（> 死区）且与实际相反时，仍判「错误·方向反转」。"""
    monkeypatch.setenv("KRONOS_NEXT_DAY_GRADE_FLAT_PCT", "0.05")
    row = {
        "anchor_close": 10.0,
        "actual_close": 10.30,       # 实际 +3%
        "pred_close": 9.90,          # 预测 −1%（明确看跌）
        "dev_close_pct": (9.90 - 10.30) / 10.30 * 100.0,
    }
    out = ledger.grade_row(row)

    assert out["direction_ok"] is False
    assert out["grade"] == "错误"
