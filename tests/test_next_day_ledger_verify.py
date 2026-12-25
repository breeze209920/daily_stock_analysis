# -*- coding: utf-8 -*-
"""次日预测台账「回填 / 回测前置检查」回归测试（2026-10-14 修复）。

覆盖：
- ``verify_pending`` 分页**扫完**所有待核对行（不再只扫最近 limit 条），最老优先；
- 无法核对的行（仓库无 bar）不阻塞其它行；
- ``run_daily_backtest`` 在仓库当日日线未刷新时**延后**且不写 ``last_backtest_date``；
- 仓库已刷新时正常回填并标记当日已跑。
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from src.services.kronos import next_day_ledger as ledger


def _use_tmp_ledger(monkeypatch, tmp_path):
    path = tmp_path / "ledger.db"
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(path))
    # 全局核查 2026-12-01：窗口/滚动清理共用 _today() 时钟——真实日期越过
    # 夹具日期 +30 天后（12-01 起），repair_verified/list_recent/prune 把
    # 10 月夹具行全部判到窗口外或直接清掉。统一冻结窗口基准日；个别用例
    # 可随后覆盖为自己的基准。
    monkeypatch.setattr(ledger, "_today", lambda: date(2026, 10, 31))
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
    # 固定台账窗口基准日，避免固定夹具随真实日期滑出 30 天保留窗口
    monkeypatch.setattr(ledger, "_today", lambda: date(2026, 10, 15))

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
    # 固定台账窗口基准日，避免固定夹具随真实日期滑出 30 天保留窗口
    monkeypatch.setattr(ledger, "_today", lambda: date(2026, 10, 15))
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


def test_inversion_warning_is_throttled_per_target(monkeypatch, tmp_path, caplog):
    """同一 (写入日, 目标日) 的时间倒挂告警只完整打印一次，其余按间隔折叠。"""
    _use_tmp_ledger(monkeypatch, tmp_path)
    monkeypatch.setattr(ledger, "_load_actual", _fixed_actual)
    monkeypatch.setattr(
        ledger, "_inversion_log_state",
        {"key": None, "pending": 0, "last_ts": 0.0},
    )
    monkeypatch.setattr(ledger, "_INVERSION_LOG_INTERVAL_SEC", 60.0)

    with caplog.at_level(logging.WARNING, logger="KronosNextDayLedger"):
        for i in range(5):
            assert ledger.record_forecast(
                stock_code=f"60062{i}", stock_name="测试标的",
                as_of_date="2026-11-01", target_date="2026-11-02",
                summary=_summary(), market="cn", now="2026-11-05",
            ) is False

    inversion = [r for r in caplog.records if "时间倒挂" in r.getMessage()]
    assert len(inversion) == 1
    assert "600620" in inversion[0].getMessage()
    assert ledger._inversion_log_state["pending"] == 4

    # 间隔置 0 关闭节流：恢复逐条告警（排障模式）
    caplog.clear()
    monkeypatch.setattr(ledger, "_INVERSION_LOG_INTERVAL_SEC", 0.0)
    with caplog.at_level(logging.WARNING, logger="KronosNextDayLedger"):
        for i in range(3):
            assert ledger.record_forecast(
                stock_code=f"60063{i}", stock_name="测试标的",
                as_of_date="2026-11-01", target_date="2026-11-02",
                summary=_summary(), market="cn", now="2026-11-05",
            ) is False
    assert len([r for r in caplog.records if "时间倒挂" in r.getMessage()]) == 3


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


def test_record_forecast_persists_band_metadata(monkeypatch, tmp_path):
    """加宽前带宽与生效口径必须落库：这是 walk-forward 复核唯一无歧义的输入。

    背景：加宽倍数会乘进高低点，从最终四价反推加宽前宽度是多解的
    （legacy 表在 4.5%~6% 区间有 2 组解，实测 3,282/6,692 行命中）。
    """
    _use_tmp_ledger(monkeypatch, tmp_path)
    monkeypatch.setattr(ledger, "_load_actual", _fixed_actual)

    summary = dict(_summary())
    summary.update({"next_day_band_mode": "v3", "next_day_band_width_pre_pct": 2.3456})
    assert ledger.record_forecast(
        stock_code="600623", stock_name="华谊集团",
        as_of_date="2026-10-28", target_date="2026-10-29",
        summary=summary, market="cn", engine_tier="engine",
        verify_on_record=False, now="2026-10-28",
    ) is True

    row = ledger.list_recent(days=30, limit=10)[0]
    assert row["band_mode"] == "v3"
    assert row["band_width_pre_pct"] == pytest.approx(2.346)   # 落库保留 3 位小数
    # 未加宽的档位（面板/先验）不臆造口径：不传就留空
    assert ledger.record_forecast(
        stock_code="600624", stock_name="测试标的",
        as_of_date="2026-10-28", target_date="2026-10-29",
        summary=_summary(), market="cn", engine_tier="kronos",
        verify_on_record=False, now="2026-10-28",
    ) is True
    conn = ledger._connect()
    try:
        empty = conn.execute(
            "SELECT band_mode, band_width_pre_pct FROM next_day_forecasts "
            "WHERE stock_code = '600624'"
        ).fetchone()
    finally:
        conn.close()
    assert tuple(empty) == (None, None)


def test_apply_close_mode_blends_and_clamps(monkeypatch):
    """引擎台账路径必须与面板档同口径地执行 KRONOS_NEXT_DAY_CLOSE_MODE。

    背景（VER-1）：`run_market_retention` 不走 `_finalize_display_prices`，
    该环境变量对它完全无效；生产 engine 档收盘 MAPE 模型 2.711% 输给
    昨收基线 2.649%，扩张窗口样本外最优点在 k≈0.35–0.40。
    """
    summary = {"last_close": 10.0, "next_day_open": 10.0,
               "next_day_high": 10.5, "next_day_low": 9.5,
               "next_day_close": 10.4}

    monkeypatch.setenv("KRONOS_NEXT_DAY_CLOSE_MODE", "model")
    assert ledger._apply_close_mode(summary, code="600623", anchor_close=10.0) == summary

    monkeypatch.setenv("KRONOS_NEXT_DAY_CLOSE_MODE", "blend")
    blended = ledger._apply_close_mode(summary, code="600623", anchor_close=10.0)
    assert blended["next_day_close"] == pytest.approx(10.2)   # 昨收与模型各半
    # 其它分量与非价格键不受影响，且不修改入参
    assert summary["next_day_close"] == 10.4
    assert blended["next_day_high"] == 10.5

    monkeypatch.setenv("KRONOS_NEXT_DAY_CLOSE_MODE", "anchor")
    anchored = ledger._apply_close_mode(summary, code="600623", anchor_close=10.0)
    assert anchored["next_day_close"] == pytest.approx(10.0)

    # 收盘被夹回高低包络，避免破坏 OHLC 物理一致性
    tight = dict(summary, next_day_high=10.05, next_day_close=10.4)
    monkeypatch.setenv("KRONOS_NEXT_DAY_CLOSE_MODE", "anchor")
    clamped = ledger._apply_close_mode(tight, code="600623", anchor_close=10.3)
    assert clamped["next_day_close"] == pytest.approx(10.05)


def test_apply_high_low_floor_expands_band(monkeypatch):
    """引擎台账路径必须执行 HIGH/LOW_FLOOR_PCT（此前该路径完全绕过 ``_finalize_display_prices``）。

    地板是最终包络下沿：夹完仍要保持 high ≥ max(开, 收)、low ≤ min(开, 收)。
    """
    summary = {"last_close": 10.0, "next_day_open": 10.0,
               "next_day_high": 10.1, "next_day_low": 9.9,
               "next_day_close": 10.05}

    monkeypatch.setenv("KRONOS_NEXT_DAY_HIGH_FLOOR_PCT", "0")
    monkeypatch.setenv("KRONOS_NEXT_DAY_LOW_FLOOR_PCT", "0")
    assert ledger._apply_high_low_floor(summary, code="600623", anchor_close=10.0) == summary

    monkeypatch.setenv("KRONOS_NEXT_DAY_HIGH_FLOOR_PCT", "2.0")
    monkeypatch.setenv("KRONOS_NEXT_DAY_LOW_FLOOR_PCT", "1.5")
    widened = ledger._apply_high_low_floor(summary, code="600623", anchor_close=10.0)
    assert widened["next_day_high"] == pytest.approx(10.20)   # 昨收 +2.0%
    assert widened["next_day_low"] == pytest.approx(9.85)     # 昨收 -1.5%
    assert summary["next_day_high"] == 10.1                   # 不修改入参
    # 地板不得把收盘夹破：open/close 已在地板内侧
    assert widened["next_day_close"] == 10.05


def test_final_ohlc_guard_reapplies_target_day_limits_when_floors_disabled(monkeypatch):
    """最终后处理须按目标日规则重新限幅，覆盖上市豁免到常规限幅的切换。"""
    monkeypatch.setenv("KRONOS_NEXT_DAY_HIGH_FLOOR_PCT", "0")
    monkeypatch.setenv("KRONOS_NEXT_DAY_LOW_FLOOR_PCT", "0")
    rates = {
        "2026-10-29": None,  # IPO 豁免日
        "2026-10-30": 10.0,  # 主板常规交易日
        "2026-11-02": 20.0,  # 创业板窗口结束后的常规交易日
    }
    seen = []

    def _target_rate(code, *, name=None, as_of=None):
        seen.append((code, name, as_of))
        return rates[as_of]

    monkeypatch.setattr("src.services.ohlc_forecast.price_limit_pct_for", _target_rate)
    raw = {
        "last_close": 10.0,
        "next_day_open": 12.345,
        "next_day_high": 13.456,
        "next_day_low": 6.789,
        "next_day_close": 12.567,
    }

    exempt = ledger._apply_high_low_floor(
        raw, code="300750", name="测试标的", anchor_close=10.0, as_of="2026-10-29"
    )
    assert tuple(exempt[key] for key in (
        "next_day_open", "next_day_high", "next_day_low", "next_day_close"
    )) == pytest.approx((12.35, 13.46, 6.79, 12.57))

    regular = ledger._apply_high_low_floor(
        raw, code="600623", name="测试标的", anchor_close=10.0, as_of="2026-10-30"
    )
    assert tuple(regular[key] for key in (
        "next_day_open", "next_day_high", "next_day_low", "next_day_close"
    )) == pytest.approx((11.0, 11.0, 9.0, 11.0))

    resumed = ledger._apply_high_low_floor(
        raw, code="300750", name="测试标的", anchor_close=10.0, as_of="2026-11-02"
    )
    assert tuple(resumed[key] for key in (
        "next_day_open", "next_day_high", "next_day_low", "next_day_close"
    )) == pytest.approx((12.0, 12.0, 8.0, 12.0))
    assert seen == [
        ("300750", "测试标的", "2026-10-29"),
        ("600623", "测试标的", "2026-10-30"),
        ("300750", "测试标的", "2026-11-02"),
    ]
    for result in (exempt, regular, resumed):
        assert result["next_day_high"] >= max(result["next_day_open"], result["next_day_close"])
        assert result["next_day_low"] <= min(result["next_day_open"], result["next_day_close"])


def test_band_scale_shrinks_v3_multiplier(monkeypatch):
    """``KRONOS_NEXT_DAY_BAND_SCALE`` 只缩放超出 1.0 的倍数部分，默认 1.0 不改口径。"""
    from src.services.quant.jiayi_composite_score import _amplitude_bucket_ks

    monkeypatch.setenv("KRONOS_NEXT_DAY_BAND_MODE", "v3")
    monkeypatch.delenv("KRONOS_NEXT_DAY_BAND_SCALE", raising=False)
    assert _amplitude_bucket_ks(2.0) == (5.0, 2.5)   # <3% 档，未缩比

    monkeypatch.setenv("KRONOS_NEXT_DAY_BAND_SCALE", "0.6")
    k_high, k_low = _amplitude_bucket_ks(2.0)
    assert k_high == pytest.approx(3.4)              # 1 + 0.6 * (5.0 - 1)
    assert k_low == pytest.approx(1.9)               # 1 + 0.6 * (2.5 - 1)

    monkeypatch.setenv("KRONOS_NEXT_DAY_BAND_SCALE", "0")
    assert _amplitude_bucket_ks(2.0) == (1.0, 1.0)   # 退化为未加宽


def test_migration_adds_band_columns_and_csv_export(monkeypatch, tmp_path):
    """老库升级自动补列，且 CSV 导出带上新列（顺序固定供离线脚本消费）。"""
    path = _use_tmp_ledger(monkeypatch, tmp_path)
    conn = ledger._connect()
    try:
        conn.execute("ALTER TABLE next_day_forecasts DROP COLUMN band_mode")
        conn.execute("ALTER TABLE next_day_forecasts DROP COLUMN band_width_pre_pct")
        conn.execute(
            "INSERT INTO next_day_forecasts (stock_code, stock_name, as_of_date, target_date,"
            " predicted_at, market, anchor_close, shrink_k, pred_close, created_at)"
            " VALUES ('600623', '华谊集团', '2026-10-28', '2026-10-29',"
            " '2026-10-28T15:00:00', 'cn', 10.0, 1.0, 10.0, '2026-10-28T15:00:00')"
        )
        conn.commit()
    finally:
        conn.close()

    # 模拟老库：删列后重新连接应自动补齐
    ledger.ensure_schema()
    conn = ledger._connect()
    try:
        columns = {r[1] for r in conn.execute("PRAGMA table_info(next_day_forecasts)")}
    finally:
        conn.close()
    assert {"band_mode", "band_width_pre_pct"} <= columns

    header = ledger.render_csv(days=30).splitlines()[0]
    assert "band_mode" in header and "band_width_pre_pct" in header
    assert path.exists()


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


# ---------------- 历史错日回填修复（2026-10-30） ----------------
def _insert_verified(conn, code: str, target: str, *,
                     actual: tuple[float, float, float, float],
                     verified_at: str, pred_close: float = 10.0) -> None:
    actual_open, actual_high, actual_low, actual_close = actual
    conn.execute(
        "INSERT OR IGNORE INTO next_day_forecasts ("
        "stock_code, stock_name, as_of_date, target_date, predicted_at, market,"
        "anchor_close, shrink_k, pred_open, pred_high, pred_low, pred_close, created_at,"
        "actual_open, actual_high, actual_low, actual_close, dev_close_pct, verified_at"
        ") VALUES (?, ?, ?, ?, ?, 'cn', 10.0, 1.0, 10.0, 10.2, 9.8, ?, ?,"
        " ?, ?, ?, ?, ?, ?)",
        (code, code, "2026-10-27", target, "2026-10-27T15:00:00", pred_close,
         "2026-10-27T15:00:00", actual_open, actual_high, actual_low, actual_close,
         round((pred_close - actual_close) / actual_close * 100.0, 3), verified_at),
    )


def _warehouse_bars(bars):
    return lambda days: {(str(code), day): bar for code, day, bar in bars}


def test_repair_verified_rewrites_wrong_day_actual(monkeypatch, tmp_path):
    """10-29 盘中快照被写成 10-28 实际值：仓库有真值时必须重写且幂等。"""
    _use_tmp_ledger(monkeypatch, tmp_path)
    monkeypatch.setattr(
        ledger, "_warehouse_bars_for_days",
        _warehouse_bars([("002062", "2026-10-28",
                          {"open": 8.20, "high": 8.30, "low": 8.10, "close": 8.23})]),
    )
    conn = ledger._connect()
    try:
        _insert_verified(conn, "002062", "2026-10-28", actual=(8.05, 8.05, 8.05, 8.05),
                         verified_at="2026-10-29T10:19:36")
        conn.commit()
    finally:
        conn.close()

    out = ledger.repair_verified(days=30)
    assert out["repaired"] == 1 and out["cleared"] == 0

    conn = ledger._connect()
    try:
        row = conn.execute(
            "SELECT actual_close, dev_close_pct FROM next_day_forecasts WHERE stock_code = '002062'"
        ).fetchone()
    finally:
        conn.close()
    assert row["actual_close"] == 8.23
    assert row["dev_close_pct"] == round((10.0 - 8.23) / 8.23 * 100.0, 3)
    # 幂等：再跑一次不再改写
    assert ledger.repair_verified(days=30)["repaired"] == 0


def test_repair_verified_keeps_matching_actual(monkeypatch, tmp_path):
    """与仓库真值一致的行（含除权行：实际值本身正确）不应被打扰。"""
    _use_tmp_ledger(monkeypatch, tmp_path)
    monkeypatch.setattr(
        ledger, "_warehouse_bars_for_days",
        _warehouse_bars([("600519", "2026-10-28",
                          {"open": 10.0, "high": 10.2, "low": 9.8, "close": 10.0})]),
    )
    conn = ledger._connect()
    try:
        _insert_verified(conn, "600519", "2026-10-28", actual=(10.0, 10.2, 9.8, 10.0),
                         verified_at="2026-10-29T21:40:00")
        conn.commit()
    finally:
        conn.close()

    out = ledger.repair_verified(days=30)
    assert out["ok"] == 1 and out["repaired"] == 0


def test_repair_verified_clears_wrong_day_without_truth(monkeypatch, tmp_path):
    """仓库还没有目标日日线时，盘中核对的行只能回到待核对，不能留着错值。"""
    _use_tmp_ledger(monkeypatch, tmp_path)
    monkeypatch.setattr(ledger, "_warehouse_bars_for_days", lambda days: {})
    monkeypatch.setattr(ledger, "_verified_in_later_session", lambda *a, **k: True)
    conn = ledger._connect()
    try:
        _insert_verified(conn, "002805", "2026-10-28", actual=(9.66, 9.66, 9.66, 9.66),
                         verified_at="2026-10-29T10:19:36")
        conn.commit()
    finally:
        conn.close()

    out = ledger.repair_verified(days=30)
    assert out["cleared"] == 1
    rows = ledger.list_recent(days=30, limit=10)
    assert rows[0]["actual_close"] is None and rows[0]["verified_at"] is None
    # 清空后不再属于「已核对」样本，再跑扫描为 0
    assert ledger.repair_verified(days=30)["scanned"] == 0


def test_repair_verified_dry_run_does_not_write(monkeypatch, tmp_path):
    _use_tmp_ledger(monkeypatch, tmp_path)
    monkeypatch.setattr(
        ledger, "_warehouse_bars_for_days",
        _warehouse_bars([("002805", "2026-10-28",
                          {"open": 8.2, "high": 8.4, "low": 8.0, "close": 8.3})]),
    )
    conn = ledger._connect()
    try:
        _insert_verified(conn, "002805", "2026-10-28", actual=(9.66, 9.66, 9.66, 9.66),
                         verified_at="2026-10-29T10:19:36")
        conn.commit()
    finally:
        conn.close()

    out = ledger.repair_verified(days=30, dry_run=True)
    assert out["dry_run"] is True and out["repaired"] == 1
    conn = ledger._connect()
    try:
        close = conn.execute(
            "SELECT actual_close FROM next_day_forecasts WHERE stock_code = '002805'"
        ).fetchone()["actual_close"]
    finally:
        conn.close()
    assert close == 9.66


def test_cli_repair_help_renders_literal_percent(monkeypatch, capsys):
    """argparse 会把 help 文本当 %-模板格式化，字面 ``%`` 必须转义成 ``%%``。"""
    monkeypatch.setattr("sys.argv", ["next_day_ledger.py", "repair", "--help"])
    with pytest.raises(SystemExit) as exc:
        ledger._main()
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "--tolerance-pct" in out and "1.0%" in out

