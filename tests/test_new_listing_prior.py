# -*- coding: utf-8 -*-
"""新股统计先验（listing-prior-v1）口径回归（不触网）。

锁住四件事：
① 板块分组 / 三级合并（精确格 → 年龄段 → 板块级）/ 留一法；
② 上市初期无涨跌幅窗口（按「已知交易日数」判定，不依赖上市日辅助表）；
③ 先验四价严格由样本中位数外推，且不冒充引擎档；
④ 全量四价覆盖审计把 ``degraded`` 与 ``fresh`` 分开，榜单剔除 ``listing-prior``。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

import pandas as pd
import pytest

from src.services.kronos import new_listing_prior as prior_mod


def _sample(code: str, close_ret: float, gap: float, high_excess: float,
            low_excess: float, amplitude: float = 0.03) -> list:
    return [code, close_ret, gap, high_excess, low_excess, amplitude]


def _contract_dates(days_back: int = 1) -> tuple:
    """构造自洽的 ``(锚点日, 目标日)``：目标日必须正好是锚点日的下一交易日。

    写死日期会随日历推进腐烂——口径闸门 ``validate_forecast_contract`` 会以
    ``target_not_next_session`` 整批拒绝，覆盖审计就只剩 0 只。
    """
    from src.core.trading_calendar import is_market_open, nth_trading_day

    cursor = date.today()
    remaining = days_back
    while remaining > 0:
        cursor -= timedelta(days=1)
        if is_market_open("cn", cursor):
            remaining -= 1
    anchor = cursor
    return anchor.isoformat(), nth_trading_day("cn", anchor, 2).isoformat()


def _stats(cells: dict, *, window: dict | None = None) -> dict:
    return {"version": "listing-prior-v1", "window": window or {}, "samples": cells}


@pytest.fixture(autouse=True)
def _clear_stats_cache():
    prior_mod._STATS_CACHE["key"] = None
    prior_mod._STATS_CACHE["payload"] = {}
    yield
    prior_mod._STATS_CACHE["key"] = None
    prior_mod._STATS_CACHE["payload"] = {}


def test_board_of_classifies_bse_kc_cy_and_main():
    assert prior_mod.board_of("920285") == "BJ"
    assert prior_mod.board_of("830799") == "BJ"
    assert prior_mod.board_of("301718") == "KC_CY"
    assert prior_mod.board_of("688981") == "KC_CY"
    assert prior_mod.board_of("600519") == "MAIN"


def test_lookup_prior_uses_exact_age_cell_and_excludes_self():
    """留一法：样本 ≥30 时用精确格，且必须剔除自身 code（否则自己统计自己）。"""
    samples = [_sample(f"600{i:03d}", 0.01, 0.0, 0.005, 0.002) for i in range(40)]
    samples.append(_sample("600999", 0.50, 0.0, 0.30, 0.10))   # 自身的极端值
    out = prior_mod.lookup_prior("600999", "MAIN", 3, stats=_stats({"MAIN:3": samples}))

    assert out["level"] == "age"
    assert out["n"] == 40                                      # 41 - 自身 1 条
    assert out["medians"]["close_ret"] == pytest.approx(0.01)
    assert out["medians"]["high_excess"] == pytest.approx(0.005)


def test_lookup_prior_merges_age_bucket_when_exact_cell_is_thin():
    """单格 <30 时并入年龄段，但绝不把其它年龄段的数据混进来。"""
    cells = {
        "MAIN:3": [_sample(f"6003{i:02d}", 0.01, 0.0, 0.005, 0.002) for i in range(15)],
        "MAIN:4": [_sample(f"6004{i:02d}", 0.02, 0.0, 0.005, 0.002) for i in range(20)],
        "MAIN:9": [_sample(f"6009{i:02d}", 0.09, 0.0, 0.005, 0.002) for i in range(40)],
    }
    out = prior_mod.lookup_prior("600999", "MAIN", 3, stats=_stats(cells))

    assert out["level"] == "bucket"
    assert out["n"] == 35                                      # 15 + 20，不含 MAIN:9
    assert out["medians"]["close_ret"] < 0.09


def test_lookup_prior_falls_back_to_board_when_bucket_is_thin():
    cells = {
        "MAIN:1": [_sample(f"6001{i:02d}", 0.01, 0.0, 0.005, 0.002) for i in range(10)],
        "MAIN:6": [_sample(f"6006{i:02d}", 0.02, 0.0, 0.005, 0.002) for i in range(12)],
        "MAIN:7": [_sample(f"6007{i:02d}", 0.03, 0.0, 0.005, 0.002) for i in range(12)],
    }
    out = prior_mod.lookup_prior("600999", "MAIN", 6, stats=_stats(cells))

    assert out["level"] == "board"
    assert out["n"] == 34


def test_lookup_prior_returns_none_without_samples():
    assert prior_mod.lookup_prior("600001", "MAIN", 3, stats=_stats({})) is None


def test_confidence_caps_below_engine_escalation_threshold():
    assert prior_mod._confidence_for(0) == 5.0
    assert prior_mod._confidence_for(100) == 15.0
    assert prior_mod._confidence_for(100_000) == 35.0        # 封顶，永不冒充模型精度


def test_no_limit_window_uses_age_not_listing_table():
    """创业板/科创板前 5 日、北交所/主板首日不设涨跌幅；窗口外恢复板块正常上限。"""
    assert prior_mod.in_no_limit_window_by_age("301718", 5) is True
    assert prior_mod.in_no_limit_window_by_age("301718", 6) is False
    assert prior_mod.in_no_limit_window_by_age("920285", 1) is True
    assert prior_mod.in_no_limit_window_by_age("920285", 2) is False
    assert prior_mod.in_no_limit_window_by_age("600519", 1) is True
    assert prior_mod.in_no_limit_window_by_age("600519", 2) is False
    assert prior_mod.in_no_limit_window_by_age("600519", None) is False


def test_price_limit_for_new_listing_skips_only_inside_window():
    from src.core.price_limit import price_limit_for_new_listing

    assert price_limit_for_new_listing("301718", 5) is None
    assert price_limit_for_new_listing("301718", 6) == pytest.approx(0.20)
    assert price_limit_for_new_listing("920285", 1) is None
    assert price_limit_for_new_listing("920285", 2) == pytest.approx(0.30)
    assert price_limit_for_new_listing("600519", 2) == pytest.approx(0.10)
    assert price_limit_for_new_listing("600519", None) == pytest.approx(0.10)


def _fake_helpers() -> dict:
    return {
        "timestamps": lambda ts, count, market=None: [pd.Timestamp(ts) + pd.Timedelta(days=1)],
        "market": lambda code: "cn",
    }


def _fake_df(closes: list) -> pd.DataFrame:
    dates = pd.date_range("2026-10-20", periods=len(closes), freq="B")
    return pd.DataFrame({"close": closes, "timestamps": dates})


def test_prior_forecast_builds_four_prices_strictly_from_medians(monkeypatch, tmp_path):
    from src.services.kronos import deterministic as det

    stats_file = tmp_path / "stats.json"
    samples = [
        _sample(f"600{i:02d}", 0.02, 0.01, 0.005, 0.003) for i in range(35)
    ]
    stats_file.write_text(json.dumps(_stats({"MAIN:3": samples})), encoding="utf-8")
    monkeypatch.setenv("NEXT_DAY_NEW_LISTING_STATS_PATH", str(stats_file))
    monkeypatch.setattr(det, "_load_service_helpers", _fake_helpers)
    monkeypatch.setattr(
        det, "_prepare_inputs", lambda code, lookback, helpers, preset_df=None: (
            _fake_df([9.8, 9.9, 10.0]), "warehouse", "测试新股"
        ),
    )

    out = prior_mod.prior_forecast("600999")

    assert out["success"] is True
    assert out["engine_tier"] == "listing-prior"
    assert out["model_type"] == prior_mod.SOURCE_TAG
    summary = out["summary"]
    assert summary["last_close"] == pytest.approx(10.0)
    assert summary["next_day_open"] == pytest.approx(10.1)          # 10 × (1+1%)
    assert summary["next_day_close"] == pytest.approx(10.2)         # 10 × (1+2%)
    assert summary["next_day_high"] == pytest.approx(10.251)        # 10.2 × (1+0.5%)
    assert summary["next_day_low"] == pytest.approx(10.0697)        # 10.1 × (1-0.3%)
    # 诚实口径：先验值就是展示值，不存在另一份"模型原始价"
    assert summary["next_day_raw_open"] == summary["next_day_open"]
    assert summary["next_day_raw_close"] == summary["next_day_close"]
    assert summary["next_day_action"] == "watch"
    assert summary["next_day_prior_sample"] == 35
    assert out["prior_meta"]["board"] == "MAIN"
    assert out["prior_meta"]["age"] == 3
    assert out["prior_meta"]["sample"] == 35
    assert out["next_trading_date"] == "2026-10-23"


def test_prior_forecast_reuses_preset_frame_without_network(monkeypatch, tmp_path):
    """盘后预取帧（1~19 根）直接当锚点，不再触发一次联网取数。"""
    from src.services.kronos import deterministic as det
    from src.services.kronos import service as svc

    stats_file = tmp_path / "stats.json"
    samples = [_sample(f"600{i:02d}", 0.02, 0.01, 0.005, 0.003) for i in range(35)]
    stats_file.write_text(json.dumps(_stats({"MAIN:3": samples})), encoding="utf-8")
    monkeypatch.setenv("NEXT_DAY_NEW_LISTING_STATS_PATH", str(stats_file))
    monkeypatch.setattr(det, "_load_service_helpers", _fake_helpers)
    monkeypatch.setattr(svc, "_warehouse_history_is_fresh", lambda *a, **k: True)

    def _no_network(*args, **kwargs):
        raise AssertionError("有预取帧时不应再联网取数")

    monkeypatch.setattr(det, "_prepare_inputs", _no_network)
    preset = pd.DataFrame({
        "date": pd.date_range("2026-10-20", periods=3, freq="B"),
        "open": [9.7, 9.8, 9.9], "high": [9.9, 10.0, 10.1],
        "low": [9.6, 9.7, 9.8], "close": [9.8, 9.9, 10.0],
    })

    out = prior_mod.prior_forecast("600999", preset_df=preset)

    assert out["success"] is True
    assert out["prior_meta"]["age"] == 3
    assert out["summary"]["next_day_close"] == pytest.approx(10.2)


def test_prior_forecast_refuses_when_engine_threshold_reached(monkeypatch, tmp_path):
    """≥20 根日线应走兜底/引擎，先验不得越界接管。"""
    from src.services.kronos import deterministic as det

    monkeypatch.setenv("NEXT_DAY_NEW_LISTING_STATS_PATH", str(tmp_path / "stats.json"))
    monkeypatch.setattr(det, "_load_service_helpers", _fake_helpers)
    monkeypatch.setattr(
        det, "_prepare_inputs", lambda code, lookback, helpers, preset_df=None: (
            _fake_df([10.0] * 20), "warehouse", "老股"
        ),
    )

    out = prior_mod.prior_forecast("600999")

    assert out["success"] is False
    assert "不在新股统计先验适用范围" in out["error"]


def test_prior_forecast_reports_missing_stats(monkeypatch, tmp_path):
    from src.services.kronos import deterministic as det

    monkeypatch.setenv("NEXT_DAY_NEW_LISTING_STATS_PATH", str(tmp_path / "missing.json"))
    monkeypatch.setattr(det, "_load_service_helpers", _fake_helpers)
    monkeypatch.setattr(
        det, "_prepare_inputs", lambda code, lookback, helpers, preset_df=None: (
            _fake_df([9.8, 9.9, 10.0]), "warehouse", "测试新股"
        ),
    )

    out = prior_mod.prior_forecast("600999")

    assert out["success"] is False
    assert "统计先验产物缺失" in out["error"]


def test_collect_samples_skips_invalid_prices_and_groups_by_board_age():
    from scripts.build_new_listing_cohort_stats import collect_samples

    frame = pd.DataFrame([
        {"code": "301718", "trade_date": "2026-10-20", "open": 10.0, "high": 10.5,
         "low": 9.8, "close": 10.2},
        {"code": "301718", "trade_date": "2026-10-21", "open": 10.3, "high": 10.6,
         "low": 10.1, "close": 10.4},
        {"code": "301718", "trade_date": "2026-10-22", "open": 0.0, "high": 0.0,
         "low": 0.0, "close": 0.0},
    ])

    cells = collect_samples(frame)

    assert list(cells) == ["KC_CY:1"]                 # 第二根起价格非法，不产出 age=2
    sample = cells["KC_CY:1"][0]
    assert sample[0] == "301718"
    assert sample[1] == pytest.approx(10.4 / 10.2 - 1.0, abs=1e-6)    # close_ret
    assert sample[2] == pytest.approx(10.3 / 10.2 - 1.0, abs=1e-6)    # gap
    assert sample[3] == pytest.approx(10.6 / 10.4 - 1.0, abs=1e-6)    # high_excess


def test_build_all_coverage_splits_degraded_from_fresh(monkeypatch, tmp_path):
    """``fresh + degraded + failed == requested``，且 item 上带 degraded/prior_meta。"""
    from src.services.quant import jiayi_composite_score as jcs
    from src.services.quant import next_day_four_price_all as fp_all

    as_of, target = _contract_dates()
    universe = {"600000": {"name": "浦发银行"}, "301718": {}, "920285": {}}
    fresh = {
        "open": 8.26, "high": 8.36, "low": 8.23, "close": 8.32, "prev_close": 8.26,
        "source": "engine", "as_of_date": as_of, "target_date": target,
    }
    prior = {
        "open": 10.1, "high": 10.25, "low": 10.07, "close": 10.2, "prev_close": 10.0,
        "source": "listing-prior", "degraded": True,
        "prior_meta": {"board": "KC_CY", "age": 5, "sample": 92},
        "as_of_date": as_of, "target_date": target,
    }
    preds = {"600000": fresh, "301718": prior, "920285": prior}
    monkeypatch.setattr(jcs, "_load_quant_universe", lambda: universe)
    monkeypatch.setattr(
        jcs, "predict_ohlc",
        lambda code, tier="engine", preset_df=None, **_: dict(preds[code]),
    )
    monkeypatch.setattr(fp_all, "_ledger_write_window_ok", lambda now=None: True)
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "ledger.db"))

    out = fp_all.build_all(out_path=str(tmp_path / "four_price.json"), record_ledger=False)
    cov = out["coverage"]

    assert cov["requested"] == 3
    assert (cov["succeeded"], cov["fresh"], cov["degraded"], cov["failed"]) == (3, 1, 2, 0)
    assert cov["fresh"] + cov["degraded"] + cov["failed"] == cov["requested"]
    assert {c["code"] for c in cov["degraded_codes"]} == {"301718", "920285"}
    assert out["items"]["301718"]["degraded"] is True
    assert out["items"]["301718"]["prior_meta"]["sample"] == 92
    assert "degraded" not in out["items"]["600000"]


def _write_ledger(path, rows) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE next_day_forecasts (
            stock_code TEXT, stock_name TEXT, target_date TEXT, predicted_at TEXT,
            anchor_close REAL, pred_open REAL, pred_high REAL, pred_low REAL, pred_close REAL,
            model_raw_amplitude_pct REAL, prob_up REAL, engine_tier TEXT, unavailable_reason TEXT,
            dev_close_pct REAL, dev_high_pct REAL, dev_low_pct REAL
        );
        """
    )
    conn.executemany("INSERT INTO next_day_forecasts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()


def test_rank_excludes_listing_prior_rows(tmp_path, monkeypatch):
    """先验档既不能进榜，也不能被算成「被剔除的兜底档」（口径必须与引擎覆盖一致）。"""
    from src.services import ledger_four_price_rank as rank_mod

    path = tmp_path / "ledger.db"
    _write_ledger(path, [
        ("600001", "甲", "2026-10-19", "2026-10-16T20:31:00",
         10.0, 10.0, 10.3, 9.8, 10.2, 3.0, None, "engine", None, None, None, None),
        # 先验档"涨幅"最夸张，但根本不是方向预测
        ("301718", "新股", "2026-10-19", "2026-10-16T20:31:00",
         10.0, 10.0, 15.0, 9.0, 15.0, None, None, "listing-prior", None, None, None, None),
    ])
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(path))
    monkeypatch.setenv("NEXT_DAY_FOUR_PRICE_ALL_PATH", str(tmp_path / "missing.json"))

    out = rank_mod.rank(limit=5)

    assert out["cohort_size"] == 1
    assert [it["stock_code"] for it in out["gainers"]] == ["600001"]
    assert "301718" not in [it["stock_code"] for it in out["losers"]]
    assert out["excluded_fallback"] == 0
