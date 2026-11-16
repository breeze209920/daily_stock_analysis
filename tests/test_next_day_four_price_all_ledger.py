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


def _contract_dates(days_back: int = 1) -> tuple:
    """构造自洽的 ``(锚点日, 目标日)``：锚点 = 今天之前第 N 个交易日，目标 = 锚点次一交易日。

    口径闸门 ``validate_forecast_contract`` 要求目标日必须正好是锚点日的下一交易日；
    写死日期会随日历推进腐烂（跨周末/节假日就变成「目标日不是次一交易日」）。
    """
    from src.core.trading_calendar import is_market_open, nth_trading_day

    cursor = date.today()
    anchor = None
    remaining = days_back
    while remaining > 0:
        cursor -= timedelta(days=1)
        if is_market_open("cn", cursor):
            anchor = cursor
            remaining -= 1
    return anchor.isoformat(), nth_trading_day("cn", anchor, 2).isoformat()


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
    as_of, target = _contract_dates()
    stats = fp_all.record_items_to_ledger(_items(target, as_of=as_of))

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
    as_of, target = _contract_dates()
    first = fp_all.record_items_to_ledger(_items(target, as_of=as_of))
    second = fp_all.record_items_to_ledger(_items(target, as_of=as_of))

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
    as_of, target = _contract_dates()
    pred = {"open": 8.26, "high": 8.36, "low": 8.23, "close": 8.32, "prev_close": 8.26,
            "model_raw_close": 8.317, "source": "engine",
            "as_of_date": as_of, "target_date": target}
    monkeypatch.setattr(jcs, "_load_quant_universe", lambda: universe)
    monkeypatch.setattr(jcs, "predict_ohlc", lambda code, tier="engine", preset_df=None, **_: dict(pred))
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


def test_build_all_reports_coverage_and_failed_codes(ledger_path, monkeypatch, tmp_path):
    """全量跑必须自带覆盖审计：只写 count 时"跑了一半"与"全量成功"在产物里长得一样。"""
    from src.services.quant import jiayi_composite_score as jcs

    target = _future_target()
    universe = {
        "600000": {"name": "浦发银行"},
        "002926": {"name": "华西证券"},
        "600001": {"name": "邯郸钢铁"},
    }
    as_of, target = _contract_dates()
    pred = {"open": 8.26, "high": 8.36, "low": 8.23, "close": 8.32, "prev_close": 8.26,
            "source": "engine", "as_of_date": as_of, "target_date": target}
    monkeypatch.setattr(jcs, "_load_quant_universe", lambda: universe)
    # 600001 预测不可用 → 必须出现在 failed 清单里，而不是静默缺席
    monkeypatch.setattr(
        jcs, "predict_ohlc",
        lambda code, tier="engine", preset_df=None, **_: dict(pred) if code != "600001" else None,
    )
    monkeypatch.setattr(fp_all, "_ledger_write_window_ok", lambda now=None: True)

    out = fp_all.build_all(out_path=str(tmp_path / "four_price.json"), record_ledger=False)
    cov = out["coverage"]

    assert cov["universe"] == 3 and cov["requested"] == 3
    assert cov["succeeded"] == 2 and cov["failed"] == 1
    assert cov["coverage_pct"] == pytest.approx(66.67)
    assert cov["target_dates"] == {target: 2}
    assert cov["failed_codes"] == [{"code": "600001", "reason": "prediction_unavailable"}]
    # 锚点分布与陈旧锚点：本用例两只票锚点一致 → 无滞后
    assert cov["as_of_dates"] == {as_of: 2}
    assert cov["expected_target_date"] == target
    assert cov["stale_anchor"] == 0


def test_build_all_flags_stale_anchor_without_counting_as_failure(ledger_path, monkeypatch, tmp_path):
    """数据滞后 ≠ 预测失败：锚点没跟上最新交易日的票要单独计数，且仍算 succeeded。

    2026-10-28 实测：仓库里部分个股日线仍停在 09-18，它们的四价是给 09-21 算的；
    若把这批票混进「最新目标日」的榜单，就是拿一个月前的预测排名。覆盖审计必须能把
    「跑了但数据滞后」和「没跑出来」分开。
    """
    from src.services.quant import jiayi_composite_score as jcs

    target = _future_target()
    universe = {"600000": {"name": "浦发银行"}, "002926": {"name": "华西证券"}}
    as_of, target = _contract_dates()
    stale_as_of, stale_target = _contract_dates(days_back=30)
    fresh = {"open": 8.26, "high": 8.36, "low": 8.23, "close": 8.32, "prev_close": 8.26,
             "source": "engine", "as_of_date": as_of, "target_date": target}
    stale = {**fresh, "as_of_date": stale_as_of, "target_date": stale_target}
    preds = {"600000": fresh, "002926": stale}
    monkeypatch.setattr(jcs, "_load_quant_universe", lambda: universe)
    monkeypatch.setattr(
        jcs, "predict_ohlc", lambda code, tier="engine", preset_df=None, **_: dict(preds[code]),
    )
    monkeypatch.setattr(fp_all, "_ledger_write_window_ok", lambda now=None: True)

    out = fp_all.build_all(out_path=str(tmp_path / "four_price.json"), record_ledger=False)
    cov = out["coverage"]

    assert cov["succeeded"] == 2 and cov["failed"] == 0
    assert cov["as_of_dates"] == {as_of: 1, stale_as_of: 1}
    assert cov["target_dates"] == {target: 1, stale_target: 1}
    assert cov["expected_target_date"] == target
    assert cov["stale_anchor"] == 1
    assert cov["contract_rejected"] == 0


def test_build_all_reports_exception_reason_in_failed_codes(ledger_path, monkeypatch, tmp_path):
    from src.services.quant import jiayi_composite_score as jcs

    monkeypatch.setattr(jcs, "_load_quant_universe", lambda: {"600000": {"name": "浦发银行"}})

    def boom(code, tier="engine", preset_df=None, **_):
        raise RuntimeError("warehouse down")

    monkeypatch.setattr(jcs, "predict_ohlc", boom)
    monkeypatch.setattr(fp_all, "_ledger_write_window_ok", lambda now=None: True)

    out = fp_all.build_all(out_path=str(tmp_path / "four_price.json"), record_ledger=False)

    assert out["count"] == 0
    assert out["coverage"]["failed_codes"][0] == {
        "code": "600000", "reason": "RuntimeError: warehouse down",
    }


def test_build_all_carries_predictor_failure_reason(ledger_path, monkeypatch, tmp_path):
    """``failed_codes.reason`` 要带「为什么算不出来」，不能再只剩统一占位词。

    2026-10-28 实测：12 只新股只有 4~19 个交易日，引擎要 30 根、兜底要 20 行，
    统一写成 ``prediction_unavailable`` 时只能翻日志才能定位；这里把它落进产物。
    """
    from src.services.quant import jiayi_composite_score as jcs

    monkeypatch.setattr(jcs, "_load_quant_universe", lambda: {"301718": {"name": "某新股"}})

    def insufficient(code, tier="engine", preset_df=None, *, error_out=None, assessment=None):
        if error_out is not None:
            error_out["reason"] = "已取到 5 个交易日的日线数据，量化引擎预测至少需要 30 个交易日"
        return None

    monkeypatch.setattr(jcs, "predict_ohlc", insufficient)
    monkeypatch.setattr(fp_all, "_ledger_write_window_ok", lambda now=None: True)

    out = fp_all.build_all(out_path=str(tmp_path / "four_price.json"), record_ledger=False)

    assert out["count"] == 0
    assert out["coverage"]["failed_codes"] == [{
        "code": "301718",
        "reason": "已取到 5 个交易日的日线数据，量化引擎预测至少需要 30 个交易日",
    }]


def test_forecast_for_day_reads_exact_target_day(ledger_path):
    from src.services.kronos.next_day_ledger import forecast_for_day, record_forecast

    as_of, target = _contract_dates()
    assert record_forecast(
        stock_code="600000.SH", stock_name="浦发银行",
        as_of_date=as_of, target_date=target,
        summary={
            "last_close": 8.26, "next_day_open": 8.26, "next_day_high": 8.36,
            "next_day_low": 8.23, "next_day_close": 8.32,
        },
        engine_tier="engine", verify_on_record=False,
    )

    hit = forecast_for_day("600000", target)
    assert hit is not None
    assert (hit["open"], hit["high"], hit["low"], hit["close"]) == (8.26, 8.36, 8.23, 8.32)
    assert hit["prev_close"] == pytest.approx(8.26)
    assert hit["target_date"] == target

    # 目标日不完全匹配时绝不外推
    assert forecast_for_day("600000", _future_target(days=4)) is None


def test_full_run_inside_trading_session_does_not_write_ledger(ledger_path, monkeypatch, tmp_path):
    """时段闸：盘中（锚点未收盘）的全量跑只写文件、不写台账。

    理由：台账对 (code,target_date) 幂等（INSERT OR IGNORE，只留第一次），
    盘中写进去的次日预测会**挡住**当天收盘后那份正确的值——当晚 20:30 的 cron 也盖不回去。
    """

    from src.services.quant import jiayi_composite_score as jcs

    target = _future_target()
    as_of, target = _contract_dates()
    pred = {"open": 8.26, "high": 8.36, "low": 8.23, "close": 8.32, "prev_close": 8.26,
            "source": "engine", "as_of_date": as_of, "target_date": target}
    monkeypatch.setattr(jcs, "_load_quant_universe", lambda: {"600000": {"name": "浦发银行"}})
    monkeypatch.setattr(jcs, "predict_ohlc", lambda code, tier="engine", preset_df=None, **_: dict(pred))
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
