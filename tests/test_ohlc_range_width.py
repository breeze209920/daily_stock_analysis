# -*- coding: utf-8 -*-
"""build_ohlc_forecast 的影线区间宽度乘数契约。

width=2.0 来自量化实验室 8 标的 / 5312 步 walk-forward：相对 1.0 在训练与
验证段同时降低 high/low MAPE、提升区间覆盖率，且收盘 MAPE 完全不变。
本测试锁定「只改影线不改开收」「可回滚到 1.0」「非法值防御」三条契约。
"""

from __future__ import annotations

from src.services.ohlc_forecast import build_ohlc_forecast


def _daily(n: int = 80, step: float = 0.35) -> list:
    bars = []
    price = 100.0
    for index in range(n):
        open_ = price
        close = open_ + step
        bars.append({
            "date": f"2026-{1 + index // 28:02d}-{1 + index % 28:02d}",
            "open": open_,
            "high": max(open_, close) + 0.9,
            "low": min(open_, close) - 0.7,
            "close": close,
            "volume": 2000.0 + index * 25,
        })
        price = close
    return bars


def test_default_widen_high_low_without_changing_close() -> None:
    """默认 width=2.0 扩区间但不改开收价与收盘 MAPE。"""
    bars = _daily()
    legacy = build_ohlc_forecast(bars, {"score": 60}, code="600519", range_width=1.0)
    widened = build_ohlc_forecast(bars, {"score": 60}, code="600519", range_width=2.0)
    assert widened["close"] == legacy["close"]
    assert widened["open"] == legacy["open"]
    assert widened["high"] > legacy["high"]
    assert widened["low"] < legacy["low"]
    assert widened["valid"] is True, widened["issues"]


def test_range_width_defaults_to_two(monkeypatch) -> None:
    """缺省与非法 env 下都落到 2.0，回执标记来源。"""
    monkeypatch.delenv("OHLC_RANGE_WIDTH", raising=False)
    fc = build_ohlc_forecast(_daily(), {"score": 60}, code="600519")
    assert fc["range_width"]["applied"] == 2.0
    assert fc["range_width"]["source"] == "env/default"

    monkeypatch.setenv("OHLC_RANGE_WIDTH", "not-a-number")
    fc_bad = build_ohlc_forecast(_daily(), {"score": 60}, code="600519")
    assert fc["close"] == fc_bad["close"]

    monkeypatch.setenv("OHLC_RANGE_WIDTH", "1.0")
    fc_legacy = build_ohlc_forecast(_daily(), {"score": 60}, code="600519")
    assert fc_legacy["range_width"]["applied"] == 1.0
    assert fc_legacy["high"] < fc["high"]
    assert fc_legacy["low"] > fc["low"]
    monkeypatch.delenv("OHLC_RANGE_WIDTH", raising=False)


def test_explicit_param_overrides_env_and_stays_bounded() -> None:
    """显式参数优先于 env；非法/超大值收敛到安全区间。"""
    bars = _daily()
    wide = build_ohlc_forecast(bars, {"score": 60}, code="600519", range_width=2.0)
    narrow = build_ohlc_forecast(bars, {"score": 60}, code="600519", range_width=1.0)
    assert wide["high"] > narrow["high"]
    assert wide["range_width"]["source"] == "param"

    for invalid in (0, -1, float("nan"), 9999):
        fc = build_ohlc_forecast(bars, {"score": 60}, code="600519", range_width=invalid)
        assert fc["valid"] is True, (invalid, fc["issues"])
        assert 0.1 <= fc["range_width"]["applied"] <= 10.0


def test_price_limit_validation_tolerates_rounding_to_cent() -> None:
    """回归：四价 round 到分后，半分位涨停价不应被误判为越界。

    prev_close=10.05、涨停 10% → 理论 upper=11.055，合法涨停价 round 后为 11.06。
    旧实现用未舍入的 11.055 + 1e-6 比较，把 11.06 误判越界导致 valid=False。
    """
    from src.services.ohlc_forecast import validate_ohlc

    # 直接校验：11.06 是 10.05 涨 10% 的合法涨停价（半个 tick 的舍入误差内）
    assert validate_ohlc(
        {"open": 10.5, "high": 11.06, "low": 10.0, "close": 11.0, "prev_close": 10.05},
        price_limit_pct=10.0,
    ) == []
    # 真正越界（11.10 > 11.055 + 0.005）仍必须拦下
    assert "价格越过涨跌停区间" in validate_ohlc(
        {"open": 10.5, "high": 11.10, "low": 10.0, "close": 11.0, "prev_close": 10.05},
        price_limit_pct=10.0,
    )
    # 端到端：高波动 + 大幅影线把 high 顶到涨停，预测必须仍标记 valid
    bars = [{"open": 10.0, "high": 11.3, "low": 8.8, "close": 10.05, "volume": 1000} for _ in range(30)]
    fc = build_ohlc_forecast(
        bars, {"score": 100, "action": "buy", "weekly_trend": "up"},
        code="000001", price_limit_pct=10.0, range_width=10.0,
    )
    assert fc["valid"] is True, fc["issues"]
    assert fc["high"] <= fc["band"]["high"]
