# -*- coding: utf-8 -*-
"""「固定预测 × 实时动态」对照与风险提示的回归测试（纯计算，不触网）。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from src.services.next_day_live_monitor import build_live_monitor

PRED = {
    "open": 7.43, "high": 7.64, "low": 7.30, "close": 7.55,
    "prev_close": 7.53, "target_date": "2026-10-16",
}

SH = ZoneInfo('Asia/Shanghai')


def test_stale_seconds_treats_naive_timestamp_as_shanghai_time():
    """回归：行情 updated_at 是裸的上海时间，按 UTC 解释会让"距今"恒为负（−8h），
    滞后检测会静默失效——2026-10-15 由盘中巡检脚本首次运行发现。"""
    updated = (datetime.now(SH) - timedelta(seconds=30)).replace(tzinfo=None)
    out = build_live_monitor(PRED, _live(updated_at=updated.isoformat()))

    assert out['dynamic']['stale_seconds'] == pytest.approx(30, abs=5)
    assert 'live_stale' not in [w['code'] for w in out['warnings']]


def test_stale_seconds_never_negative_on_clock_skew():
    """行情时间戳略晚于本机（时钟漂移）时按 0 处理，不出现"负数滞后"。"""
    future = (datetime.now(SH) + timedelta(minutes=5)).replace(tzinfo=None)
    out = build_live_monitor(PRED, _live(updated_at=future.isoformat()))
    assert out['dynamic']['stale_seconds'] == 0.0


def _live(**overrides) -> dict:
    data = {
        "open": 7.45, "price": 7.50, "high": 7.58, "low": 7.41, "prev_close": 7.53,
        "change_pct": -0.40, "market_phase": "intraday", "is_trading": True,
        "trade_date": "2026-10-16", "updated_at": datetime.now(timezone.utc).isoformat(),
        "data_source": "eastmoney",
    }
    data.update(overrides)
    return data


def test_comparable_session_yields_offsets_and_range_position():
    out = build_live_monitor(PRED, _live())

    assert out["compare"]["comparable"] is True
    assert out["compare"]["breached"] is None
    assert out["compare"]["band_covered"] is True
    # 实时价 7.50 落在 [7.30, 7.64] 的 (7.50-7.30)/(7.64-7.30) = 58.8% 位置
    assert out["compare"]["range_position_pct"] == pytest.approx(58.8, abs=0.2)
    assert out["compare"]["last_pct"] == pytest.approx(-0.66, abs=0.02)
    assert out["dynamic"]["high"] == 7.58 and out["dynamic"]["low"] == 7.41
    # 不断言「无任何提示」：实时预判与固定预测背离属于合法提示（见 today_bias_diverges 用例）
    assert [w["code"] for w in out["warnings"]] in ([], ["today_bias_diverges"])


def test_live_low_below_predicted_low_is_danger():
    out = build_live_monitor(PRED, _live(low=7.21))

    assert out["compare"]["breached"] == "below"
    assert out["compare"]["band_covered"] is False
    danger = [w for w in out["warnings"] if w["level"] == "danger"]
    assert [w["code"] for w in danger] == ["broke_predicted_low"]
    assert "7.21" in danger[0]["text"] and "7.30" in danger[0]["text"]


def test_live_high_above_predicted_high_is_warn():
    out = build_live_monitor(PRED, _live(high=7.70))

    assert out["compare"]["breached"] == "above"
    codes = [w["code"] for w in out["warnings"]]
    assert "broke_predicted_high" in codes
    assert next(w["level"] for w in out["warnings"]
                if w["code"] == "broke_predicted_high") == "warn"


def test_near_band_edges_are_warned_but_not_breached():
    out = build_live_monitor(PRED, _live(high=7.62, low=7.32))

    codes = sorted(w["code"] for w in out["warnings"])
    assert {"near_predicted_high", "near_predicted_low"} <= set(codes)
    assert out["compare"]["breached"] is None


def test_different_session_suppresses_comparison_and_explains():
    """固定预测目标日是 10-16，实时行情还停在 10-15 → 不做对照，只给口径提示。"""
    out = build_live_monitor(PRED, _live(trade_date="2026-10-15"))

    assert out["compare"]["comparable"] is False
    assert out["compare"]["last_pct"] is None
    assert out["compare"]["range_position_pct"] is None
    assert [w["code"] for w in out["warnings"]] == ["different_session"]
    assert "2026-10-15" in out["warnings"][0]["text"]


def test_closed_session_marks_recent_quote():
    out = build_live_monitor(
        PRED, _live(market_phase="postmarket", is_trading=False))

    assert out["is_trading"] is False
    assert "session_closed" in [w["code"] for w in out["warnings"]]
    assert out["compare"]["comparable"] is True   # 已收盘但仍是同一交易日的最终值


def test_stale_quote_is_warned():
    old = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    out = build_live_monitor(PRED, _live(updated_at=old))

    assert "live_stale" in [w["code"] for w in out["warnings"]]
    assert out["dynamic"]["stale_seconds"] > 120


def test_missing_live_is_fail_open():
    out = build_live_monitor(PRED, None)

    assert out["live_available"] is False
    assert out["dynamic"]["high"] is None
    assert [w["code"] for w in out["warnings"]] == ["live_unavailable"]
    # 固定预测侧不受影响，仍能给出目标日
    assert out["prediction_target_date"] == "2026-10-16"


def test_missing_prediction_is_reported_without_crash():
    out = build_live_monitor(None, _live())

    assert out["prediction_status"] == "unavailable"
    assert out["compare"]["comparable"] is False
    assert "prediction_unavailable" in [w["code"] for w in out["warnings"]]


def test_band_warn_pct_zero_disables_near_warnings():
    out = build_live_monitor(PRED, _live(high=7.63, low=7.31), band_warn_pct=0)
    assert not [w for w in out["warnings"] if w["code"].startswith("near_")]


# ── 动态开盘 / 动态预估收盘 / 当天涨跌预判 ──────────────────────────────


def test_dynamic_open_exposed_for_auction_and_session():
    """集合竞价 09:25 后开盘价即确定：动态行必须带上 open（之后不再变化）。"""
    out = build_live_monitor(
        PRED, _live(open=7.46, market_phase="premarket", is_trading=False),
        now=datetime(2026, 10, 16, 9, 26, tzinfo=SH))

    assert out["dynamic"]["open"] == pytest.approx(7.46)
    # 集合竞价阶段：以开盘价为锚预估收盘
    assert out["dynamic"]["close_estimate"] == pytest.approx(7.46)
    assert out["dynamic"]["close_estimate_method"] == "auction_open"
    assert "集合竞价" in out["dynamic"]["close_estimate_note"]


def test_close_estimate_shifts_from_vwap_to_last_as_session_progresses():
    """早盘以均价为锚、尾盘几乎等于最新价——同一天两个时点的预估必须不同。"""
    live = _live(open=7.40, price=7.80, high=7.85, low=7.35, volume=10_000.0,
                 amount=7_500_000.0)   # VWAP = 7.5
    early = build_live_monitor(PRED, live, now=datetime(2026, 10, 16, 10, 0, tzinfo=SH))
    late = build_live_monitor(PRED, live, now=datetime(2026, 10, 16, 14, 55, tzinfo=SH))

    assert early["dynamic"]["vwap"] == pytest.approx(7.5, abs=0.01)
    assert early["dynamic"]["close_estimate_method"] == "vwap_to_last"
    # 早盘：0.875×7.5 + 0.125×7.8 = 7.5375；尾盘：0.004×7.5 + 0.996×7.8 ≈ 7.798
    assert early["dynamic"]["close_estimate"] == pytest.approx(7.54, abs=0.02)
    assert late["dynamic"]["close_estimate"] == pytest.approx(7.80, abs=0.02)
    assert late["dynamic"]["close_estimate"] > early["dynamic"]["close_estimate"]


def test_vwap_unit_is_self_corrected_against_day_range():
    """回归（2026-10-15 线上核对发现）：行情源的 volume 单位可能是股而不是手，
    按手折算会得到约 1/100 的均价（价格 11.41 → VWAP 0.114）。用当日高低区间自校验。"""
    # volume 按「股」：amount / volume = 7.50（落在当日区间内）
    shares = build_live_monitor(
        PRED, _live(price=7.60, high=7.70, low=7.30, volume=1_000_000.0, amount=7_500_000.0),
        now=datetime(2026, 10, 16, 10, 0, tzinfo=SH))
    assert shares["dynamic"]["vwap"] == pytest.approx(7.5, abs=0.01)

    # volume 按「手」：amount / (volume×100) = 7.50
    lots = build_live_monitor(
        PRED, _live(price=7.60, high=7.70, low=7.30, volume=10_000.0, amount=7_500_000.0),
        now=datetime(2026, 10, 16, 10, 0, tzinfo=SH))
    assert lots["dynamic"]["vwap"] == pytest.approx(7.5, abs=0.01)


def test_vwap_rejected_when_outside_day_range():
    """两种折算都不落在当日区间内时，宁可不用均价锚（退化为开盘价→最新价）。"""
    out = build_live_monitor(
        PRED, _live(price=7.60, high=7.70, low=7.30, volume=1_000_000.0, amount=9_999.0),
        now=datetime(2026, 10, 16, 10, 0, tzinfo=SH))
    assert out["dynamic"]["vwap"] is None
    assert out["dynamic"]["close_estimate_method"] == "open_to_last"


def test_close_estimate_is_actual_close_after_market_closes():
    out = build_live_monitor(PRED, _live(price=7.62, market_phase="postmarket", is_trading=False))

    assert out["dynamic"]["close_estimate"] == pytest.approx(7.62)
    assert out["dynamic"]["close_estimate_method"] == "closed"
    assert "已收盘" in out["dynamic"]["close_estimate_note"]


def test_close_estimate_degrades_without_volume():
    """缺成交额时退化为「开盘价→最新价」，并在口径里说明，不臆造均价。"""
    out = build_live_monitor(
        PRED, _live(open=7.40, price=7.60, volume=None, amount=None),
        now=datetime(2026, 10, 16, 10, 0, tzinfo=SH))

    assert out["dynamic"]["vwap"] is None
    assert out["dynamic"]["close_estimate_method"] == "open_to_last"
    assert "缺少成交额" in out["dynamic"]["close_estimate_note"]


@pytest.mark.parametrize("price,expected", [
    (7.62, "up"),      # +1.2% vs 昨收 7.53
    (7.44, "down"),    # -1.2%
    (7.54, "flat"),    # +0.13% → 震荡带内
])
def test_today_bias_labels(price, expected):
    out = build_live_monitor(
        PRED, _live(price=price, market_phase="postmarket", is_trading=False))

    assert out["today_bias"]["label"] == expected
    assert out["today_bias"]["change_pct"] == pytest.approx(
        (price - 7.53) / 7.53 * 100, abs=0.02)
    if expected != "flat":
        assert out["today_bias"]["strength"] in ("strong", "weak")


def test_today_bias_strength_threshold():
    strong = build_live_monitor(PRED, _live(price=7.62, market_phase="postmarket", is_trading=False))
    weak = build_live_monitor(PRED, _live(price=7.56, market_phase="postmarket", is_trading=False))
    assert strong["today_bias"]["strength"] == "strong"
    assert weak["today_bias"]["strength"] == "weak"


def test_divergence_between_intraday_bias_and_fixed_prediction_is_flagged():
    """固定预测看涨（收盘 7.55 > 昨收 7.53），但盘中预判下跌 → 必须提示背离。"""
    out = build_live_monitor(
        PRED,
        _live(price=7.44, market_phase="intraday", is_trading=True, trade_date="2026-10-16"),
        now=datetime(2026, 10, 16, 14, 30, tzinfo=SH))

    codes = [w["code"] for w in out["warnings"]]
    assert "today_bias_diverges" in codes
    text = next(w["text"] for w in out["warnings"] if w["code"] == "today_bias_diverges")
    assert "不一致" in text and "注意修正预期" in text


def test_no_divergence_warning_when_directions_agree():
    out = build_live_monitor(
        PRED,
        _live(price=7.60, market_phase="intraday", is_trading=True, trade_date="2026-10-16"),
        now=datetime(2026, 10, 16, 14, 30, tzinfo=SH))

    assert "today_bias_diverges" not in [w["code"] for w in out["warnings"]]
