# -*- coding: utf-8 -*-
"""交易决策辅助服务单测：纯计算，无网络依赖。

覆盖：模式区分、T+2 两段迭代、诚实性降级（abstain / 反向）、
盈利空间与盈亏比、回测校验、数据不足边界。
"""

from __future__ import annotations

import math

from src.services import trading_decision_assist as tda


def _bars(n: int = 40, drift: float = 0.05, base: float = 10.0) -> list:
    rows = []
    for i in range(n):
        c = base + i * drift
        rows.append({
            "date": f"2026-11-{i + 1:02d}",
            "open": c - 0.03, "high": c + 0.12, "low": c - 0.15,
            "close": c, "volume": 100000 + i,
        })
    return rows


def test_short_mode_iterates_to_t2():
    result = tda.build_decision_assist(_bars(), "600519", "short")
    assert result["available"] is True
    assert result["mode"] == "short"
    assert result["method"] == "iterative-two-step-t2"
    assert result["horizon_days"] == 2
    # T+1 中间态存在，且 T+2 目标四价自洽
    assert result["t1"] is not None
    target = result["target"]
    assert target["high"] >= max(target["open"], target["close"])
    assert target["low"] <= min(target["open"], target["close"])
    for key in ("open", "high", "low", "close"):
        assert isinstance(target[key], float) and target[key] > 0


def test_long_mode_has_holding_scenario_and_clamped_horizon():
    result = tda.build_decision_assist(_bars(), "000001", "long", horizon=99)
    assert result["available"] is True
    assert result["mode"] == "long"
    assert result["horizon_days"] == tda.LONG_MAX_HORIZON
    holding = result["holding"]
    assert holding is not None
    assert holding["scenario_low"] <= holding["scenario_center"] <= holding["scenario_high"]
    assert result["method"].startswith("trend-anchor-long")
    # 回归：long 模式必须与 short / unavailable 一样透传 range_widening 诊断字段，
    # 否则前端在中长线模式下拿到 null，short 与 long 的回执形状不一致。
    widening = result["range_widening"]
    assert widening is not None
    assert widening["applied"] is True
    assert widening["strategy"] == "sqrt_horizon_band"
    assert widening["band_pct"] > 0


def test_probability_is_bounded_and_never_fabricated():
    for mode in ("short", "long"):
        result = tda.build_decision_assist(_bars(), "600519", mode)
        assert result["available"] is True
        p = result["up_probability"]
        assert 0.0 <= p <= 1.0
        # 弱信号概率被钳制在方向信号的实证区间内（0.38~0.62），不得包装成高确定性
        assert 0.38 - 1e-9 <= p <= 0.62 + 1e-9


def test_non_actionable_degrades_feasibility():
    """方向不可行动时，无论盈利空间多大都必须降级——这是诚实性底线。"""
    result = tda.build_decision_assist(_bars(), "600519", "short")
    if not result["actionable"]:
        assert result["feasibility"] == "insufficient"
        assert "数据不足" in result["feasibility_cn"]


def test_disclaimer_always_present():
    result = tda.build_decision_assist(_bars(), "600519", "short")
    assert result["available"] is True
    assert result["disclaimer"]
    assert "非投资建议" in result["disclaimer"]


def test_price_limit_by_board():
    # 创业板 20%、北交所 30%、主板 10%：T+2 预测不得越界
    for code, limit in (("300750", 20.0), ("688981", 20.0), ("830799", 30.0), ("600519", 10.0)):
        result = tda.build_decision_assist(_bars(), code, "short")
        assert result["available"] is True
        base = result["base_price"]
        target = result["target"]
        for key in ("open", "high", "low", "close"):
            assert target[key] <= base * (1 + limit / 100) + 0.02
            assert target[key] >= base * (1 - limit / 100) - 0.02


def test_insufficient_bars():
    for bars in ([], _bars(1)):
        result = tda.build_decision_assist(bars, "600519", "short")
        assert result["available"] is False
        assert result["reason"]


def test_invalid_mode_falls_back_to_short():
    result = tda.build_decision_assist(_bars(), "600519", "bogus")
    assert result["mode"] == "short"


def test_nan_and_missing_values_are_dropped():
    bars = _bars(30)
    bars[5]["close"] = float("nan")
    bars[6]["high"] = None
    result = tda.build_decision_assist(bars, "600519", "short")
    assert result["available"] is True
    for key in ("open", "high", "low", "close"):
        val = result["target"][key]
        assert val is None or math.isfinite(val)


def test_verify_assist_reports_honestly():
    assist = tda.build_decision_assist(_bars(), "600519", "short")
    actual = {"open": 11.0, "high": 11.5, "low": 10.8, "close": 11.1}
    verified = tda.verify_assist(assist, actual)
    assert verified["available"] is True
    assert "close" in verified["fields"]
    assert isinstance(verified["range_covers_close"], bool)
    assert isinstance(verified["direction_hit"], bool)
    assert "actual_change_pct" in verified


def test_verify_assist_handles_missing():
    assert tda.verify_assist(None, {})["available"] is False
    assert tda.verify_assist({"available": False}, {})["available"] is False


# ---- 2026-12-15 全流程审计修复回归（P03/P04/P05/P09） ----

def test_unavailable_payload_matches_available_shape():
    """P05：降级回执必须与成功回执同字段形状，前端全必填契约不能在降级路径拿到缺字段。"""
    full = tda.build_decision_assist(_bars(), "600519", "short")
    empty = tda.build_decision_assist([], "600519", "short")
    assert empty["available"] is False
    assert set(full.keys()).issubset(set(empty.keys())), "降级回执缺少成功回执的字段"
    assert set(empty["target"].keys()) == set(full["target"].keys())
    assert empty["target"]["open"] is None and empty["target"]["date_hint"] is None
    assert empty["t1"] is None and empty["holding"] is None and empty["confidence"] is None
    assert empty["feasibility"] == "insufficient" and empty["actionable"] is False
    assert empty["abstain"] is True and empty["reason"]


def test_extreme_latest_price_falls_back_to_anchor():
    """P03：传入 1e12 这类脏最新价不得产出 upside/downside=-100% 的失真空间。"""
    normal = tda.build_decision_assist(_bars(), "600519", "short")
    extreme = tda.build_decision_assist(_bars(), "600519", "short", latest_price=1e12)
    assert extreme["available"] is True
    assert extreme["base_price"] == normal["base_price"], "极端价应回落到锚定前收"
    assert extreme["upside_pct"] is not None and extreme["upside_pct"] > -100
    assert extreme["downside_pct"] is not None and extreme["downside_pct"] > -100
    assert extreme["upside_pct"] == normal["upside_pct"]
    assert any("最新价" in r for r in extreme["reasons"]), "降级理由必须如实记录"


def test_dirty_ohlc_rows_are_dropped():
    """P04：high<low 的错位 K 线整行丢弃，不能污染预测区间。"""
    bars = _bars(30)
    bars[-1]["high"], bars[-1]["low"] = 1.0, 99.0  # 末根脏数据
    result = tda.build_decision_assist(bars, "600519", "short")
    assert result["available"] is True
    target = result["target"]
    assert target["high"] >= target["low"], "脏行不得导致区间倒挂"
    assert all(v is None or v > 0 for v in (target["open"], target["high"], target["low"], target["close"]))


def test_date_hint_prefers_calendar_resolved_forecast_target(monkeypatch):
    forecast = {
        "available": True,
        "open": 10.0,
        "high": 10.5,
        "low": 9.5,
        "close": 10.1,
        "change_pct": 1.0,
        "as_of": "2026-12-24",
        "limit_as_of": "2026-12-31",
        "inputs": {"prev_close": 10.0},
        "direction": {},
        "confidence": {},
        "method": "test",
    }
    monkeypatch.setattr(
        tda,
        "_build_short",
        lambda bars, code, *, name=None: forecast,
    )

    result = tda.build_decision_assist(_bars(5), "600000", "short")

    assert result["target"]["date_hint"] == "2026-12-31"


def test_date_hint_is_target_not_first_bar():
    """P09：date_hint 必须是目标日（末根顺延），不是历史首根 K 线日期。"""
    bars = _bars(30)  # 2026-11-01 ~ 2026-11-30
    for mode in ("short", "long"):
        result = tda.build_decision_assist(bars, "600519", mode)
        hint = result["target"]["date_hint"]
        assert hint is not None
        assert hint > bars[-1]["date"], f"{mode}: 目标日必须晚于末根 K 线日期"
        assert hint != bars[0]["date"], f"{mode}: 不得再取历史首根日期"


# ---- T+2 区间外扩：只扩不缩 ----

def _t1_stub():
    return {
        "available": True, "open": 10.0, "high": 10.4, "low": 9.6,
        "close": 10.2, "change_pct": 2.0,
    }


def _t2_stub(*, high, low, close, atr_pct):
    return {
        "available": True, "open": 10.1, "high": high, "low": low,
        "close": close, "prev_close": 10.0, "change_pct": (close / 10.0 - 1) * 100,
        "inputs": {"atr_pct": atr_pct},
    }


def _stub_forecast_chain(monkeypatch, t1, t2):
    def fake_forecast(bars, code, target, *, name=None):
        return t1 if target == "t1" else t2

    monkeypatch.setattr(tda, "_forecast", fake_forecast)


def test_short_limit_guard_uses_target_date_and_stock_name(monkeypatch):
    from src.services import ohlc_forecast

    t1 = _t1_stub()
    t2 = _t2_stub(high=10.4, low=9.6, close=10.2, atr_pct=2.0)
    t2["limit_as_of"] = "2026-12-29"
    forecast_calls = []
    limit_calls = []

    def fake_forecast(bars, code, target, *, name=None):
        forecast_calls.append((target, name))
        return t1 if target == "t1" else t2

    def fake_limit(code, *, name=None, as_of=None):
        limit_calls.append((code, name, as_of))
        return 5.0

    monkeypatch.setattr(tda, "_forecast", fake_forecast)
    monkeypatch.setattr(ohlc_forecast, "price_limit_pct_for", fake_limit)

    result = tda._build_short(_bars(5), "600000", name="ST 测试股")

    assert forecast_calls == [("t1", "ST 测试股"), ("t2", "ST 测试股")]
    assert limit_calls == [("600000", "ST 测试股", "2026-12-29")]
    assert result["high"] <= 10.5 + 1e-9
    assert result["low"] >= 9.5 - 1e-9
    assert result["high"] >= max(result["open"], result["close"])
    assert result["low"] <= min(result["open"], result["close"])


def test_decision_assist_infers_stock_name_from_bars(monkeypatch):
    captured = {}

    def fake_short(bars, code, *, name=None):
        captured["name"] = name
        return {"available": False, "reason": "test stub"}

    monkeypatch.setattr(tda, "_build_short", fake_short)
    rows = _bars(5)
    rows[-1]["stock_name"] = "ST 测试股"

    result = tda.build_decision_assist(rows, "600000", "short")

    assert result["available"] is False
    assert captured["name"] == "ST 测试股"


def test_forecast_passes_stock_name_to_ohlc_builder(monkeypatch):
    from src.services import ohlc_forecast

    captured = {}

    def fake_builder(bars, **kwargs):
        captured.update(kwargs)
        return {"available": True}

    monkeypatch.setattr(ohlc_forecast, "build_ohlc_forecast", fake_builder)

    tda._forecast(_bars(5), "600000", "t1", name="ST 测试股")

    assert captured["name"] == "ST 测试股"
    assert captured["target"] == "t1"


def test_t2_widening_never_shrinks_existing_envelope(monkeypatch):
    """cap 小于近侧半幅时，旧实现会把 T+2 区间反向收缩并丢掉原高低包络。"""
    original = _t2_stub(high=11.0, low=10.0, close=10.05, atr_pct=0.1)
    _stub_forecast_chain(monkeypatch, _t1_stub(), original)
    result = tda._build_short(_bars(5), "600519")
    widening = result["range_widening"]
    assert widening["never_shrinks"] is True
    assert widening["floor_half"] == 0.95
    assert result["high"] >= original["high"] - 1e-9
    assert result["low"] <= original["low"] + 1e-9
    assert result["high"] >= max(result["open"], result["close"])
    assert result["low"] <= min(result["open"], result["close"])


def test_t2_widening_expands_to_atr_scale(monkeypatch):
    original = _t2_stub(high=10.5, low=10.0, close=10.2, atr_pct=2.0)
    _stub_forecast_chain(monkeypatch, _t1_stub(), original)
    result = tda._build_short(_bars(5), "600519")
    widening = result["range_widening"]
    assert widening["target_half"] >= widening["floor_half"]
    assert widening["target_half"] <= widening["cap_half"]
    assert result["high"] >= original["high"] - 1e-9
    assert result["low"] <= original["low"] + 1e-9


def test_unavailable_assist_exposes_range_widening_shape():
    empty = tda.build_decision_assist([], "600519", "short")
    full = tda.build_decision_assist(_bars(), "600519", "short")
    assert "range_widening" in empty
    assert "range_widening" in full
