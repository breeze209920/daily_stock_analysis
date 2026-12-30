# -*- coding: utf-8 -*-
"""缺口识别与 Gap-Lab 风格稳健性评估测试。"""

from src.services.ohlc_gap import (
    _normalize,
    _prev_atr_pct,
    _rolling_atr_pcts,
    _true_ranges,
    detect_gaps,
    evaluate_gap_rule,
    latest_gap,
)


def _bars(count=30, base=100.0, step=0.2):
    bars = []
    for index in range(count):
        close = base + step * index
        prev = close - step if index else close
        bars.append({
            "date": f"2026-01-{index + 1:02d}",
            "open": prev,
            "high": max(prev, close) + 0.4,
            "low": min(prev, close) - 0.4,
            "close": close,
        })
    return bars


def _gap_record(day, direction="down", close_return_pct=0.5):
    gap = 6.0 if direction == "down" else -6.0
    return {
        "date": day,
        "direction": direction,
        "kind": f"common_{direction}",
        "gap_pct": gap,
        "close_return_pct": close_return_pct,
    }


def test_detect_gaps_finds_down_breakout_and_fill():
    bars = _bars(12)
    bars[-1].update({
        "date": "2026-01-12",
        "open": 94.0,
        "high": 102.6,
        "low": 93.5,
        "close": 100.5,
    })
    records = detect_gaps(bars, min_gap_pct=1.0)
    assert records
    last = records[-1]
    assert last["direction"] == "down"
    assert last["kind"] == "breakout_down"
    assert last["filled_prev_close"] is True
    assert last["filled_prev_range"] is True
    assert abs(last["close_return_pct"] - (100.5 / 94.0 - 1) * 100) < 0.01


def test_detect_gaps_respects_min_gap_and_latest_gap():
    assert latest_gap(_bars(8), min_gap_pct=5.0) is None
    bars = _bars(8)
    bars[-1]["open"] = bars[-2]["close"] * 0.94
    bars[-1]["low"] = bars[-1]["open"] - 0.1
    gap = latest_gap(bars, min_gap_pct=3.0)
    assert gap is not None
    assert gap["direction"] == "down"


def test_rolling_atr_matches_naive_calculation():
    rows = _normalize(_bars(60))
    rolling = _rolling_atr_pcts(rows, _true_ranges(rows))
    for index in range(1, len(rows)):
        assert abs(rolling[index - 1] - _prev_atr_pct(rows, index)) < 1e-9


def test_gap_atr_uses_prior_bars_only():
    bars = _bars(20)
    last = bars[-1]
    last["open"] = bars[-2]["close"] * 0.95
    last["low"] = last["open"] - 0.2
    gap = latest_gap(bars, min_gap_pct=1.0)
    assert gap is not None
    assert gap["gap_atr"] > 0
    # 把最后一根的高低大幅拉开不应改变「缺口前」的 ATR 口径
    before = gap["gap_atr"]
    bars[-1]["high"] += 50
    assert latest_gap(bars, min_gap_pct=1.0)["gap_atr"] == before


def test_high_win_rate_dominated_by_one_day_is_not_robust():
    records = [_gap_record("2026-01-20", "down", 3.0) for _ in range(50)]
    for index in range(20):
        records.append(_gap_record(f"2026-02-{index + 1:02d}", "down", -0.1))
    report = evaluate_gap_rule(
        records,
        direction="down",
        min_gap_pct=5.0,
        max_gap_pct=7.0,
        split_date="2026-02-01",
    )
    assert report["all"]["win_rate"] >= 70.0
    assert report["robust"] is False
    assert report["sensitivity_drop_top_days"]["win_rate"] < 70.0


def test_balanced_rule_passes_time_and_sensitivity_checks():
    records = [
        _gap_record(f"2026-01-{index % 28 + 1:02d}", "down", 0.5)
        for index in range(60)
    ]
    records += [
        _gap_record(f"2026-03-{index % 10 + 1:02d}", "down", 0.5)
        for index in range(30)
    ]
    report = evaluate_gap_rule(
        records,
        direction="down",
        min_gap_pct=5.0,
        max_gap_pct=7.0,
        split_date="2026-03-01",
    )
    assert report["robust"] is True
    assert report["validation"]["count"] >= 15
    assert report["sensitivity_drop_top_days"]["win_rate"] >= 70.0


# ---------------------------------------------------------------------------
# 前收口径与质量标记（P0：缺口可比性）
# ---------------------------------------------------------------------------

def test_pre_close_overrides_prev_bar_close_on_ex_rights():
    bars = _bars(10)
    prev_bar_close = bars[-2]["close"]
    bars[-1].update({
        "date": "2026-01-10",
        "open": 10.2,
        "high": 10.5,
        "low": 10.1,
        "close": 10.3,
        "pre_close": 10.0,
    })
    record = detect_gaps(bars, min_gap_pct=1.0)[-1]
    assert record["prev_close"] == 10.0
    assert record["prev_close_source"] == "pre_close"
    assert record["prev_bar_close"] == prev_bar_close
    assert abs(record["gap_pct"] - 2.0) < 0.01
    assert "ex_rights" in record["quality_flags"]


def test_latest_gap_skips_ex_rights_and_suspended_by_default():
    bars = _bars(10)
    bars[-1].update({
        "date": "2026-01-10",
        "open": 10.2,
        "high": 10.5,
        "low": 10.1,
        "close": 10.3,
        "pre_close": 10.0,
    })
    assert latest_gap(bars, min_gap_pct=1.0) is None

    bars[-1].pop("pre_close")
    bars[-1].update({
        "open": bars[-2]["close"] * 0.95,
        "low": bars[-2]["close"] * 0.94,
        "high": bars[-2]["close"] * 0.96,
        "close": bars[-2]["close"] * 0.95,
        "volume": 0,
    })
    record = detect_gaps(bars, min_gap_pct=1.0)[-1]
    assert "suspended" in record["quality_flags"]
    assert latest_gap(bars, min_gap_pct=1.0) is None
    kept = latest_gap(bars, min_gap_pct=1.0, exclude_unusable=False)
    assert kept is not None and kept["date"] == "2026-01-10"


def test_gap_quality_flags_limit_open_new_listing_and_outlier():
    bars = _bars(12)
    prev_close = bars[-4]["close"]
    limit_up = round(prev_close * 1.05, 2)
    bars[-3].update({
        "open": limit_up,
        "high": limit_up,
        "low": round(prev_close * 1.03, 2),
        "close": limit_up,
        "pre_close": prev_close,
        "limit_up": limit_up,
        "limit_down": round(prev_close * 0.95, 2),
        "listing_days": 2,
    })
    bars[-2].update({
        "open": round(bars[-3]["close"] * 0.65, 2),
        "high": round(bars[-3]["close"] * 0.70, 2),
        "low": round(bars[-3]["close"] * 0.64, 2),
        "close": round(bars[-3]["close"] * 0.68, 2),
    })
    # 最后一根开盘回到前收，避免再产生缺口记录
    bars[-1]["open"] = bars[-2]["close"]
    records = detect_gaps(bars, min_gap_pct=1.0)
    by_date = {record["date"]: record for record in records}
    flagged = by_date["2026-01-10"]
    assert "limit_open_up" in flagged["quality_flags"]
    assert "new_listing" in flagged["quality_flags"]
    assert "ex_rights" not in flagged["quality_flags"]
    outlier = by_date["2026-01-11"]
    assert "gap_outlier" in outlier["quality_flags"]
    assert "ex_rights" not in outlier["quality_flags"]


def test_evaluate_gap_rule_excludes_unusable_flagged_records():
    records = [_gap_record(f"2026-01-{index % 28 + 1:02d}", "down", 0.5) for index in range(10)]
    bad_ex = _gap_record("2026-01-29", "down", 9.0)
    bad_ex["quality_flags"] = ["ex_rights"]
    bad_sus = _gap_record("2026-01-30", "down", 9.0)
    bad_sus["quality_flags"] = ["suspended"]
    report = evaluate_gap_rule(
        records + [bad_ex, bad_sus],
        direction="down",
        min_gap_pct=5.0,
        max_gap_pct=7.0,
    )
    assert report["all"]["count"] == 10
    assert report["excluded_flagged"] == 2


# ---------------------------------------------------------------------------
# 涨跌停 / ST / 新股窗口：按统一代码口径补算质量标记
# ---------------------------------------------------------------------------

def _last_gap_with_code(code, open_price, name=""):
    bars = _bars(8, base=100.0, step=0.0)
    bars[-1].update({
        "open": open_price,
        "high": round(open_price + 0.5, 4),
        "low": round(open_price - 0.5, 4),
        "close": open_price,
    })
    records = detect_gaps(bars, min_gap_pct=0.5, code=code, name=name)
    return records[-1]


def test_code_derives_board_limit_flags():
    main = _last_gap_with_code("600519", 110.0)
    assert "limit_open_up" in main["quality_flags"]

    st = _last_gap_with_code("600519", 105.0, name="*ST测试")
    assert "limit_open_up" in st["quality_flags"]

    growth_below = _last_gap_with_code("300750", 110.0)
    assert "limit_open_up" not in growth_below["quality_flags"]
    growth_at = _last_gap_with_code("300750", 120.0)
    assert "limit_open_up" in growth_at["quality_flags"]

    bse = _last_gap_with_code("920748", 130.0)
    assert "limit_open_up" in bse["quality_flags"]


def test_new_listing_window_labels_and_skips_derived_limits(monkeypatch):
    from src.services import ohlc_gap

    monkeypatch.setattr(ohlc_gap, "_may_be_new_listing", lambda code, count: True)
    monkeypatch.setattr(ohlc_gap, "_in_new_listing_window", lambda code, as_of: True)
    record = _last_gap_with_code("300750", 115.0)
    assert "new_listing" in record["quality_flags"]
    assert "limit_open_up" not in record["quality_flags"]


# ---------------------------------------------------------------------------
# 缺口质量汇总（P2-1）：假缺口率、回补率与竞价量比关系
# ---------------------------------------------------------------------------

def test_gap_quality_summary_counts_false_gaps_and_fill_rates():
    from src.services.ohlc_gap import gap_quality_summary

    records = [
        {"date": "2026-01-02", "direction": "up", "gap_pct": 1.2, "filled_prev_close": True,
         "filled_prev_range": True, "close_return_pct": -0.5, "quality_flags": ["limit_open_up"],
         "prev_close_source": "pre_close", "auction_level": "real", "auction_volume_ratio": 3.0},
        {"date": "2026-01-05", "direction": "up", "gap_pct": 0.8, "filled_prev_close": False,
         "filled_prev_range": False, "close_return_pct": 1.0, "quality_flags": [],
         "prev_close_source": "prev_bar_close", "auction_level": "proxy", "auction_volume_ratio": 1.0},
        {"date": "2026-01-06", "direction": "down", "gap_pct": -2.0, "filled_prev_close": True,
         "filled_prev_range": True, "close_return_pct": 1.5, "quality_flags": [],
         "prev_close_source": "pre_close", "auction_level": "missing", "auction_volume_ratio": 2.0},
        {"date": "2026-01-07", "direction": "down", "gap_pct": -9.0, "filled_prev_close": False,
         "filled_prev_range": False, "close_return_pct": -0.2, "quality_flags": ["ex_rights"],
         "prev_close_source": "pre_close", "auction_level": "real"},
    ]
    summary = gap_quality_summary(records)

    assert summary["count"] == 4
    assert summary["usable"] == 3
    assert summary["false_gap_rate_pct"] == 25.0
    assert summary["flag_counts"] == {"limit_open_up": 1, "ex_rights": 1}
    assert summary["prev_close_source"] == {"pre_close": 3, "prev_bar_close": 1}
    assert summary["fill_prev_close_rate_pct"] == 66.67
    assert summary["fill_prev_range_rate_pct"] == 66.67
    assert summary["by_direction"]["up"]["count"] == 2
    assert summary["by_direction"]["up"]["fill_prev_close_rate_pct"] == 50.0
    assert summary["by_direction"]["down"]["count"] == 1
    assert summary["by_direction"]["down"]["fill_prev_close_rate_pct"] == 100.0
    assert summary["auction_level"] == {"real": 2, "proxy": 1, "missing": 1}

    relation = summary["auction_ratio_relation"]
    assert relation["median_auction_volume_ratio"] == 2.0
    assert relation["high"]["count"] == 1
    assert relation["high"]["fill_prev_close_rate_pct"] == 100.0
    assert relation["low"]["count"] == 2
    assert relation["low"]["fill_prev_close_rate_pct"] == 50.0


def test_gap_quality_summary_empty_and_missing_auction():
    from src.services.ohlc_gap import gap_quality_summary

    empty = gap_quality_summary([])
    assert empty["count"] == 0
    assert empty["false_gap_rate_pct"] is None
    assert empty["fill_prev_close_rate_pct"] is None
    assert empty["auction_ratio_relation"] is None

    no_auction = gap_quality_summary([
        {"date": "2026-01-02", "direction": "down", "gap_pct": -1.5, "filled_prev_close": True,
         "filled_prev_range": False, "close_return_pct": 0.3, "quality_flags": []},
    ])
    assert no_auction["auction_ratio_relation"] is None
    assert no_auction["fill_prev_close_rate_pct"] == 100.0
    assert no_auction["auction_level"] == {"unknown": 1}


def test_detect_gaps_passes_auction_fields_and_rule_reports_sample_quality():
    bars = _bars(8)
    bars[-1].update({
        "open": round(bars[-2]["close"] * 1.02, 2),
        "auction_volume_ratio": 2.5,
        "auction_level": "real",
    })
    records = detect_gaps(bars, min_gap_pct=0.5)
    assert records[-1]["auction_volume_ratio"] == 2.5
    assert records[-1]["auction_level"] == "real"

    report = evaluate_gap_rule(records, direction="up", min_gap_pct=0.5)
    assert report["sample_quality"]["count"] == len(records)
    assert report["sample_quality"]["auction_level"]["real"] >= 1
    assert report["sample_quality"]["auction_ratio_relation"] is not None


# ── P2-2 实时开盘缺口异常检查（assess_live_gap）──

def test_assess_live_gap_normal_gap_has_no_flags():
    from src.services.ohlc_gap import assess_live_gap

    out = assess_live_gap(7.45, 7.53, code="600519", name="贵州茅台", anchor_prev_close=7.53)

    assert out["available"] is True
    assert out["gap_pct"] == -1.0624
    assert out["direction"] == "down"
    assert out["flags"] == []
    assert out["severity"] == "none"
    assert out["limit_up"] == 8.283 and out["limit_down"] == 6.777
    assert out["note"] is None


def test_assess_live_gap_flags_limit_open_and_outlier():
    from src.services.ohlc_gap import assess_live_gap

    up = assess_live_gap(8.28, 7.53, code="600519", name="贵州茅台", anchor_prev_close=7.53)
    assert "limit_open_up" in up["flags"]
    assert up["severity"] == "warn"
    assert "涨停" in up["note"]

    down = assess_live_gap(6.78, 7.53, code="600519", name="贵州茅台", anchor_prev_close=7.53)
    assert "limit_open_down" in down["flags"]
    assert down["severity"] == "warn"

    outlier = assess_live_gap(100.0, 50.0, code="600519", anchor_prev_close=50.0)
    assert "gap_outlier" in outlier["flags"] and "large_gap" in outlier["flags"]
    assert outlier["severity"] == "warn"


def test_assess_live_gap_detects_ex_rights_anchor_mismatch():
    """实时前收（参考价）与固定预测的基准前收不一致 → 疑似除权除息，价格尺度不同。"""
    from src.services.ohlc_gap import assess_live_gap

    out = assess_live_gap(7.10, 7.00, code="600519", anchor_prev_close=7.53)

    assert "ex_rights" in out["flags"]
    assert out["severity"] == "warn"
    assert out["anchor_diff_pct"] == round(abs(7.00 / 7.53 - 1.0) * 100.0, 4)
    # 涨跌停按实时前收补算，而不是按预测锚点
    assert out["limit_up"] == 7.70 and out["limit_down"] == 6.30


def test_assess_live_gap_handles_missing_prices():
    from src.services.ohlc_gap import assess_live_gap

    no_prev = assess_live_gap(7.45, None, code="600519")
    assert no_prev["available"] is False
    assert no_prev["flags"] == ["prev_close_missing"]
    assert no_prev["severity"] == "info"

    no_open = assess_live_gap(None, 7.53, code="600519")
    assert no_open["available"] is False
    assert no_open["flags"] == ["open_missing"]
    assert no_open["severity"] == "none"


def test_assess_live_gap_skips_limit_calc_in_new_listing_window(monkeypatch):
    from src.services import ohlc_gap

    monkeypatch.setattr(ohlc_gap, "_may_be_new_listing", lambda code, count: True)
    monkeypatch.setattr(ohlc_gap, "_in_new_listing_window", lambda code, as_of: True)

    out = ohlc_gap.assess_live_gap(18.0, 15.0, code="301999", trade_date="2026-12-30")

    assert "new_listing" in out["flags"]
    assert out["new_listing_window"] is True
    assert out["limit_up"] is None and out["limit_down"] is None
    assert "limit_open_up" not in out["flags"]


def test_assess_live_gap_respects_explicit_limits():
    from src.services.ohlc_gap import assess_live_gap

    out = assess_live_gap(5.5, 5.0, code="600519", limit_up=5.5, limit_down=4.5)
    assert out["limit_up"] == 5.5 and out["limit_down"] == 4.5
    assert "limit_open_up" in out["flags"]


# ── 公司行为日历接入（除权事件化）──

def test_calendar_ex_rights_marks_gap_without_price_divergence(tmp_path, monkeypatch):
    from src.services import corporate_action_calendar as cal
    from src.services.ohlc_gap import assess_live_gap, is_unusable_gap

    path = tmp_path / "calendar.json"
    monkeypatch.setenv(cal.ENV_PATH_KEY, str(path))
    bars = _bars(6)
    bars[-1].update({"open": round(bars[-2]["close"] * 1.02, 2)})

    before = detect_gaps(bars, code="600519")
    assert "ex_rights" not in before[-1]["quality_flags"]
    assert before[-1]["corporate_action"] is None
    live_before = assess_live_gap(
        102.2, 100.2, code="600519", trade_date="2026-01-06", anchor_prev_close=100.2)
    assert live_before["flags"] == []

    cal.upsert_events(
        [{"code": "600519", "ex_date": "2026-01-06", "action_type": "cash_dividend",
          "cash_dividend_per_share": 0.5, "source": "manual"}],
        path=path,
    )
    after = detect_gaps(bars, code="600519")
    record = after[-1]
    assert "ex_rights" in record["quality_flags"]
    assert record["corporate_action"]["ex_date"] == "2026-01-06"
    assert record["corporate_action"]["action_type"] == "cash_dividend"
    assert is_unusable_gap(record) is True
    # 非除权日的其他缺口不受影响
    assert all("ex_rights" not in item["quality_flags"] for item in after[:-1])

    live_after = assess_live_gap(
        102.2, 100.2, code="600519", trade_date="2026-01-06", anchor_prev_close=100.2)
    assert "ex_rights" in live_after["flags"]
    assert live_after["anchor_diff_pct"] is None
    assert live_after["corporate_action"]["action_type"] == "cash_dividend"
    assert "除权" in live_after["note"]
