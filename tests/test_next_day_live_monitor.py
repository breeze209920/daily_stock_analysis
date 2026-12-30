# -*- coding: utf-8 -*-
"""「固定预测 × 实时动态」对照与风险提示的回归测试（纯计算，不触网）。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from src.services.next_day_live_monitor import (
    _dynamic_four_price,
    build_live_monitor,
    reference_prediction,
)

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


def test_non_finite_quote_fields_are_treated_as_missing():
    """Infinity / NaN 不能被当成有效行情，否则会一路传到 JSON 与前端数字。"""
    out = build_live_monitor(
        PRED,
        _live(price=float('inf'), open=float('nan'), high=-1.0, change_pct=float('inf')),
    )
    dynamic = out.get('dynamic') or {}
    assert dynamic.get('last') is None
    assert dynamic.get('open') is None
    assert dynamic.get('high') is None
    assert dynamic.get('change_pct') is None


def _live(**overrides) -> dict:
    data = {
        "open": 7.45, "price": 7.50, "high": 7.58, "low": 7.41, "prev_close": 7.53,
        "change_pct": -0.40, "market_phase": "intraday", "is_trading": True,
        "trade_date": "2026-10-16", "updated_at": datetime.now(timezone.utc).isoformat(),
        "data_source": "eastmoney",
        # 代码用于按板块取涨跌停（四价动态只受物理限制钳制，见 _day_price_limits）
        "stock_code": "600519",
    }
    data.update(overrides)
    return data


def test_live_monitor_uses_quote_trade_date_and_stock_name_for_limits(monkeypatch):
    calls = []

    def _limits(code, prev_close, *, as_of=None, name=None):
        calls.append((code, prev_close, as_of, name))
        return None, None

    monkeypatch.setattr("src.services.next_day_live_monitor._day_price_limits", _limits)
    prediction = {**PRED, "stock_name": "预测名称"}
    live = _live(stock_name="行情名称", trade_date="2026-10-29")
    build_live_monitor(prediction, live)

    assert calls == [("600519", 7.53, "2026-10-29", "行情名称")]


def test_dynamic_drift_is_reclipped_to_daily_limits_and_keeps_ohlc(monkeypatch):
    monkeypatch.setattr(
        "src.services.next_day_live_monitor._day_price_limits",
        lambda code, prev_close, *, as_of=None, name=None: (11.0, 9.0),
    )
    dynamic = _dynamic_four_price(
        pred_open=10.5,
        pred_high=11.0,
        pred_low=9.0,
        live_open=10.8,
        live_high=11.0,
        live_low=10.7,
        last=10.98,
        est_close=11.0,
        progress=0.5,
        is_trading=True,
        session="intraday",
        prev_close=10.0,
        code="600519",
        as_of="2026-10-16",
        name="测试标的",
        adjustment={"close_drift_pct": 0.8},
    )

    assert 9.0 <= dynamic["open"] <= 11.0
    assert 9.0 <= dynamic["high"] <= 11.0
    assert 9.0 <= dynamic["low"] <= 11.0
    assert 9.0 <= dynamic["close"] <= 11.0
    assert dynamic["high"] >= max(dynamic["open"], dynamic["close"])
    assert dynamic["low"] <= min(dynamic["open"], dynamic["close"])


def test_comparable_session_yields_offsets_and_range_position():
    out = build_live_monitor(PRED, _live())

    assert out["compare"]["comparable"] is True
    assert out["compare"]["breached"] is None
    assert out["compare"]["band_covered"] is True
    # 实时价 7.50 落在 [7.30, 7.64] 的 (7.50-7.30)/(7.64-7.30) = 58.8% 位置
    assert out["compare"]["range_position_pct"] == pytest.approx(58.8, abs=0.2)
    assert out["compare"]["last_pct"] == pytest.approx(-0.66, abs=0.02)
    # 开盘价对照：实时 7.45 vs 预测 7.43 = +0.27%
    assert out["compare"]["open_pct"] == pytest.approx(0.27, abs=0.02)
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
    assert out["compare"]["open_pct"] is None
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


def test_open_offset_is_none_when_either_side_is_missing():
    """回归（2026-10-16 线上截图「预测开盘 8.25 · 0.00%」）：偏差缺一侧时必须是 None，
    不能用 0 顶替——前端的 0.00% 就是被 `Number(null) === 0` 折出来的假偏差。"""
    no_pred_open = build_live_monitor(
        {k: v for k, v in PRED.items() if k != "open"}, _live())
    assert no_pred_open["compare"]["open_pct"] is None

    no_live_open = build_live_monitor(PRED, _live(open=None))
    assert no_live_open["compare"]["open_pct"] is None

    # 其余三项不受缺开盘影响
    assert no_live_open["compare"]["last_pct"] == pytest.approx(-0.66, abs=0.02)


# ── 对照值同源：由调用方指定它正在展示的那组固定预测 ────────────────────


def test_reference_prediction_normalizes_caller_values():
    ref = reference_prediction(open_=8.29, high="8.48", low=8.2, close_=8.34,
                               prev_close=8.27, target_date="2026-10-16 09:00:00")

    assert ref == {"open": 8.29, "high": 8.48, "low": 8.2, "close": 8.34,
                   "prev_close": 8.27, "target_date": "2026-10-16"}


def test_reference_prediction_is_none_without_any_price():
    """一个价都没给 = 调用方没有可对照的固定预测 → None，端点维持旧口径（评分快照）。"""
    assert reference_prediction() is None
    assert reference_prediction(prev_close=8.27, target_date="2026-10-16") is None
    # 非法价（0 / 负数 / 非数字）不算「给了价」
    assert reference_prediction(open_=0, high=-1, low="--", close_=None) is None


def test_reference_prediction_keeps_partial_input_partial():
    """只给一部分就只对照一部分：缺的一侧留空，不拿别处的数字补位。"""
    ref = reference_prediction(open_=8.29, close_=8.34, target_date="2026-10-16")

    assert ref is not None
    assert ref["open"] == 8.29 and ref["close"] == 8.34
    assert ref["high"] is None and ref["low"] is None and ref["prev_close"] is None
    # 区间缺失 → 不给区间对照（沿用 build_live_monitor 的既有门控）
    out = build_live_monitor(ref, _live(open=8.34, price=8.34, high=8.34, low=8.34))
    assert out["compare"]["comparable"] is True
    assert out["compare"]["open_pct"] is None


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


# ── 午休（11:30-13:00）口径：不能说「已收盘」，也不能把上午的价当成收盘价 ──────────


def test_lunch_break_is_not_reported_as_closed_and_close_is_still_an_estimate():
    """回归（2026-10-16 11:47 线上）：午休曾被报成 postmarket，于是最新价被当成
    「已收盘价」，四价预测里的收盘就成了 11:30 的价。行情源已单列 lunch_break。"""
    out = build_live_monitor(
        PRED,
        _live(open=7.40, price=7.60, high=7.70, low=7.35, market_phase="lunch_break",
              is_trading=False, volume=10_000.0, amount=7_500_000.0),   # VWAP=7.5
        now=datetime(2026, 10, 16, 11, 45, tzinfo=SH))

    assert out["session"] == "lunch_break"
    assert out["is_trading"] is False
    assert out["dynamic"]["close_estimate_method"] == "vwap_to_last"   # 不是 closed
    assert out["dynamic"]["close_estimate"] == pytest.approx(7.55, abs=0.02)  # 0.5×7.5+0.5×7.6
    assert "午间休市" in next(
        w["text"] for w in out["warnings"] if w["code"] == "session_closed")
    # 午休的「行情滞后」是噪音：时段说明已单独给出，这里不再报
    assert "live_stale" not in [w["code"] for w in out["warnings"]]


def test_after_close_still_uses_last_price_as_close():
    out = build_live_monitor(
        PRED,
        _live(price=7.62, market_phase="postmarket", is_trading=False),
        now=datetime(2026, 10, 16, 15, 30, tzinfo=SH))

    assert out["session"] == "postmarket"
    assert out["dynamic"]["close_estimate_method"] == "closed"
    assert out["dynamic"]["close_estimate"] == pytest.approx(7.62)


def test_non_trading_day_keeps_last_price_as_close_even_before_the_bell():
    """非交易日（周末）早上 progress=0，也不该被当成「盘前待定」——最新价就是上一交易日收盘价。"""
    out = build_live_monitor(
        PRED,
        _live(price=7.58, market_phase="non_trading", is_trading=False, trade_date="2026-10-17"),
        now=datetime(2026, 10, 17, 10, 0, tzinfo=SH))

    assert out["session"] == "non_trading"
    assert out["dynamic"]["close_estimate_method"] == "closed"
    assert out["dynamic"]["close_estimate"] == pytest.approx(7.58)


# ── 动态四价预测（当日四价的实时预测，随行情刷新）────────────────────────────


def test_dynamic_forecast_before_open_centers_on_auction_price_with_band_width():
    """盘前（只有集合竞价结果）：以竞价价为中轴、按固定区间宽度（=当天振幅量级）铺开。

    **不再夹进固定预测区间**（2026-10-16 优化）：固定预测是上一交易日收盘后生成的，跳空到
    区间之外时把它当硬边界，会让"当日高低"退化成现价重复（实测 8.34/8.34/8.34）。现在只借它的
    **振幅量级**，中心由竞价价决定；固定那份不动——两者同屏正好看出「实际怎么开 vs 原本怎么判」。
    """
    out = build_live_monitor(
        PRED,
        _live(open=7.45, price=7.45, high=7.45, low=7.45,
              market_phase="premarket", is_trading=False),
        now=datetime(2026, 10, 16, 9, 25, tzinfo=SH))

    forecast = out["dynamic_forecast"]
    assert forecast["method"] == "remaining_vol"
    assert forecast["open"] == pytest.approx(7.45)          # 集合竞价结果，已确定
    assert forecast["remaining_extent"] == pytest.approx((PRED["high"] - PRED["low"]) / 2, abs=0.01)
    assert forecast["amplitude_source"] == "fixed_band"
    # 以竞价价 7.45 为中轴 ±0.17（= 固定区间宽度的一半）
    assert forecast["high"] == pytest.approx(7.62, abs=0.01)
    assert forecast["low"] == pytest.approx(7.28, abs=0.01)
    assert forecast["high"] >= 7.45 and forecast["low"] <= 7.45
    # 与固定预测的偏离如实给出（区间跟着竞价价平移 → 两端都有偏离）
    assert out["dynamic_compare"]["low_pct"] < 0
    assert out["dynamic_compare"]["high_pct"] < 0


def test_dynamic_forecast_converges_to_realized_extremes_as_day_progresses():
    """盘中：振幅按**当日已实现振幅**外推，剩余空间随进度收缩，且不低于已实现极值。"""
    live = _live(open=7.40, price=7.50, high=7.58, low=7.41,
                 market_phase="intraday", is_trading=True)
    # early 用 10:30（进度 25% ≥ 阈值 10% → 走"盘中振幅外推"；太早的时间窗估计不可靠，故有阈值）
    early = build_live_monitor(PRED, live, now=datetime(2026, 10, 16, 10, 30, tzinfo=SH))
    late = build_live_monitor(PRED, live, now=datetime(2026, 10, 16, 14, 50, tzinfo=SH))

    early_forecast, late_forecast = early["dynamic_forecast"], late["dynamic_forecast"]
    assert early_forecast["remaining_extent"] > late_forecast["remaining_extent"]
    assert early_forecast["amplitude_source"] == "intraday"   # 用盘中数据，而不是固定区间
    # 动态预测最高不会低于已实现最高，最低不会高于已实现最低（预测只能"更宽"）
    for forecast in (early_forecast, late_forecast):
        assert forecast["high"] >= 7.58
        assert forecast["low"] <= 7.41
        assert forecast["limit_up"] is not None and forecast["high"] <= forecast["limit_up"]
        assert forecast["limit_down"] is not None and forecast["low"] >= forecast["limit_down"]
    assert late_forecast["high"] == pytest.approx(7.58, abs=0.02)   # 尾盘≈已实现
    assert late_forecast["low"] == pytest.approx(7.41, abs=0.02)


def test_dynamic_forecast_extends_beyond_stale_band_and_flags_breakout():
    """已突破固定上限时：动态预测**继续给出剩余波动**（不再被旧区间夹成"现价重复"），并如实标记突破。"""
    out = build_live_monitor(
        PRED,
        _live(price=7.70, high=7.72, low=7.44, market_phase="intraday", is_trading=True),
        now=datetime(2026, 10, 16, 11, 0, tzinfo=SH))

    forecast = out["dynamic_forecast"]
    assert forecast["high"] > 7.72                       # 最高价还能往上走，不只是已实现值
    assert forecast["low"] <= 7.44
    assert forecast["breakout"]["position"] == "above"
    assert "固定预测区间" in (forecast["breakout"]["note"] or "")
    assert out["dynamic_compare"]["high_pct"] > 0        # 偏离为正：动态预测确实高于固定上限
    assert any(w["code"] == "outside_fixed_band" for w in out["warnings"])


def test_dynamic_forecast_after_close_is_actual_four_prices():
    """已收盘：动态四价 = 当日实际四价。"""
    out = build_live_monitor(
        PRED,
        _live(open=7.40, price=7.62, high=7.66, low=7.38,
              market_phase="postmarket", is_trading=False),
        now=datetime(2026, 10, 16, 15, 30, tzinfo=SH))

    forecast = out["dynamic_forecast"]
    assert forecast["method"] == "closed"
    assert (forecast["open"], forecast["high"], forecast["low"], forecast["close"]) == (
        7.40, 7.66, 7.38, 7.62)
    assert forecast["remaining_extent"] is None


def test_dynamic_forecast_without_band_does_not_invent_prices():
    """缺固定预测区间时**用盘中振幅**预测（这正是本轮优化）；连盘中振幅都没有才退化为已实现极值。"""
    out = build_live_monitor(
        {"close": 7.55, "prev_close": 7.53, "target_date": "2026-10-16"},
        _live(price=7.50, high=7.58, low=7.41, market_phase="intraday", is_trading=True),
        now=datetime(2026, 10, 16, 10, 30, tzinfo=SH))

    forecast = out["dynamic_forecast"]
    assert forecast["method"] == "remaining_vol"
    assert forecast["amplitude_source"] == "intraday"
    assert forecast["high"] > 7.58 and forecast["low"] < 7.41
    assert out["dynamic_compare"]["high_pct"] is None

    # 连盘中振幅都没有（盘前只有竞价价）→ 不臆造，高低就是已实现极值
    quiet = build_live_monitor(
        {"close": 7.55, "prev_close": 7.53, "target_date": "2026-10-16"},
        _live(open=7.50, price=7.50, high=7.50, low=7.50,
              market_phase="premarket", is_trading=False),
        now=datetime(2026, 10, 16, 9, 20, tzinfo=SH))
    quiet_forecast = quiet["dynamic_forecast"]
    assert quiet_forecast["method"] == "last_only"
    assert quiet_forecast["high"] == pytest.approx(7.50)
    assert quiet_forecast["low"] == pytest.approx(7.50)


def test_dynamic_forecast_does_not_collapse_when_quote_is_outside_stale_band():
    """用户实测回归：固定区间 8.06~8.31 已过时、竞价 8.34 在区间之上。

    旧实现把固定区间当硬夹子 → 四价动态退化成 8.34/8.34/8.34（"现价重复"，等于没有预测）。
    新口径：振幅照旧借固定区间宽度（盘前没有日内振幅），但**中心跟着现价平移**，并如实标记突破。
    """
    prediction = {"open": 8.25, "high": 8.31, "low": 8.06, "close": 8.16,
                  "prev_close": 8.27, "target_date": "2026-10-16"}
    out = build_live_monitor(
        prediction,
        _live(open=8.34, price=8.34, high=8.34, low=8.34, prev_close=8.27,
              market_phase="premarket", is_trading=False),
        now=datetime(2026, 10, 16, 9, 25, tzinfo=SH))

    forecast = out["dynamic_forecast"]
    assert forecast["open"] == pytest.approx(8.34)
    # 关键：高低不再等于现价（旧行为），而是"现价 ± 半个固定振幅"
    assert forecast["high"] > 8.34
    assert forecast["low"] < 8.34
    assert forecast["high"] == pytest.approx(8.34 + (8.31 - 8.06) / 2, abs=0.01)
    assert forecast["low"] == pytest.approx(8.34 - (8.31 - 8.06) / 2, abs=0.01)
    assert forecast["breakout"]["position"] == "above"
    assert any(w["code"] == "outside_fixed_band" for w in out["warnings"])


def test_today_bias_reports_scale_and_probability_from_remaining_volatility():
    """「预估涨跌」不只给点估计：还要给出剩余波动量级与"收在昨收之上"的概率。"""
    above = build_live_monitor(
        PRED, _live(open=7.75, price=7.80, high=7.82, low=7.44, prev_close=7.53,
                    market_phase="intraday", is_trading=True),
        now=datetime(2026, 10, 16, 10, 30, tzinfo=SH))
    bias = above["today_bias"]
    assert bias["label"] == "up"
    assert bias["sigma_remaining_pct"] is not None and bias["sigma_remaining_pct"] > 0
    assert 0.5 < bias["up_probability"] <= 1.0
    assert bias["close_band"][0] < bias["close_band"][1]
    assert "剩余时段波动" in (bias["uncertainty_note"] or "")

    # 预估收盘正好等于昨收 → 概率就是 0.5（不是拍出来的数字）
    flat = build_live_monitor(
        PRED, _live(open=7.53, price=7.53, high=7.53, low=7.53, prev_close=7.53,
                    market_phase="intraday", is_trading=True),
        now=datetime(2026, 10, 16, 10, 30, tzinfo=SH))
    assert flat["today_bias"]["up_probability"] == pytest.approx(0.5, abs=0.02)

    # 缺剩余波动（没有振幅可用）时不给概率——不臆造
    unavailable = build_live_monitor(
        {"close": 7.55, "prev_close": 7.53, "target_date": "2026-10-16"},
        _live(open=7.50, price=7.50, high=7.50, low=7.50, prev_close=7.53,
              market_phase="premarket", is_trading=False),
        now=datetime(2026, 10, 16, 9, 20, tzinfo=SH))
    assert "up_probability" not in unavailable["today_bias"]


def test_dynamic_forecast_compensates_big_move_before_ten_percent_progress():
    """大跌/大涨补偿：已实现振幅超固定带 1.5 倍时，不等 10% 进度就切盘中口径，且不再被 3x 夹掉。

    实测场景（600623 2026-10-15）：固定带 8.80~9.04（2.7%），当日跌到 8.22、振幅 7%。
    """
    prediction = {"open": 8.90, "high": 9.04, "low": 8.80, "close": 8.88,
                  "prev_close": 8.94, "target_date": "2026-10-15"}
    live = _live(open=8.90, price=8.30, high=8.94, low=8.22, prev_close=8.94,
                 change_pct=-7.14, market_phase="intraday", is_trading=True)
    out = build_live_monitor(prediction, live, now=datetime(2026, 10, 15, 9, 40, tzinfo=SH))

    forecast = out["dynamic_forecast"]
    assert forecast["amplitude_source"] == "intraday_big_move"   # 9:40 进度仅 4%，仍提前切换
    assert forecast["amplitude"] >= (9.04 - 8.80) * 1.5          # 振幅明显放宽
    assert forecast["low"] <= 8.22                               # 当日实际最低被包住
    assert forecast["high"] >= 8.94


def test_dynamic_forecast_amplitude_never_below_day_change():
    """振幅下界 = 当日净涨跌幅（当日区间必然包含它）：连固定区间都没有时，也要按跌幅给宽度。"""
    out = build_live_monitor(
        {"close": 7.20, "prev_close": 7.53, "target_date": "2026-10-16"},
        _live(open=7.45, price=7.20, high=7.18, low=7.18, prev_close=7.53,
              change_pct=-4.38, market_phase="premarket", is_trading=False),
        now=datetime(2026, 10, 16, 9, 26, tzinfo=SH))

    forecast = out["dynamic_forecast"]
    assert forecast["amplitude_source"] in ("change_only", "intraday", "intraday_big_move")
    assert forecast["amplitude"] >= 4.38, forecast


# ── P2-2 实时缺口异常检查接入 ──

def test_gap_check_is_attached_without_anomaly_for_normal_open():
    out = build_live_monitor(PRED, _live())

    gap = out["gap_check"]
    assert gap is not None and gap["available"] is True
    assert gap["flags"] == []
    assert not [w for w in out["warnings"] if w["code"].startswith("gap_")]


def test_gap_check_warns_on_ex_rights_anchor_mismatch():
    """实时前收 7.00 与预测基准前收 7.53 相差 7.6% → 疑似除权除息，必须提示。"""
    out = build_live_monitor(
        PRED, _live(open=7.10, price=7.10, low=7.05, high=7.15, prev_close=7.00))

    assert "gap_ex_rights" in [w["code"] for w in out["warnings"]]
    assert "ex_rights" in out["gap_check"]["flags"]
    text = next(w["text"] for w in out["warnings"] if w["code"] == "gap_ex_rights")
    assert "7.00" in text and "7.53" in text


def test_gap_check_warns_on_limit_open():
    out = build_live_monitor(
        PRED, _live(open=8.28, price=8.28, high=8.28, low=8.28, prev_close=7.53))

    assert "gap_limit_open" in [w["code"] for w in out["warnings"]]
    assert "limit_open_up" in out["gap_check"]["flags"]
    assert out["gap_check"]["limit_up"] == 8.283


def test_gap_check_is_none_without_live_open():
    out = build_live_monitor(PRED, _live(open=None))

    assert out["gap_check"] is None


def test_gap_check_reports_missing_prev_close():
    out = build_live_monitor(PRED, _live(prev_close=None))

    assert out["gap_check"]["available"] is False
    assert "gap_unverified" in [w["code"] for w in out["warnings"]]


def test_gap_check_uses_corporate_action_calendar(tmp_path, monkeypatch):
    """实时前收与预测锚点一致时，公司行为日历仍能把当日标成除权并提示。"""
    from src.services import corporate_action_calendar as cal

    path = tmp_path / "calendar.json"
    monkeypatch.setenv(cal.ENV_PATH_KEY, str(path))
    cal.upsert_events(
        [{"code": "600519", "ex_date": "2026-10-16", "action_type": "cash_dividend",
          "cash_dividend_per_share": 0.5, "source": "manual"}],
        path=path,
    )

    out = build_live_monitor(PRED, _live())

    assert "ex_rights" in out["gap_check"]["flags"]
    assert out["gap_check"]["anchor_diff_pct"] is None
    assert out["gap_check"]["corporate_action"]["ex_date"] == "2026-10-16"
    warning = next(w for w in out["warnings"] if w["code"] == "gap_ex_rights")
    assert "公司行为日历" in warning["text"] and "除权" in warning["text"]
