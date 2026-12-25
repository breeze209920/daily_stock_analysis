# -*- coding: utf-8 -*-
"""次日四价精度护栏单测：tick 半值向上吸附 / 涨跌停裁剪 / 高低包络 / 展示口径。"""

from __future__ import annotations

import math

import pytest

from src.services.kronos.service import _snap_to_tick, _tick_size_for
from src.services.quant.jiayi_composite_score import (
    _finalize_display_prices,
    predict_ohlc,
)

# ----------------------------------------------------------------------
# tick 吸附：半值向上（交易所口径），且不受二进制除法噪声影响
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        (12.345, 12.35),   # 半值 → 向上（旧实现 round() 半偶会得 12.34）
        (3.005, 3.01),     # 浮点除法噪声（300.49999…）→ 仍须向上
        (10.005, 10.01),
        (2.674, 2.67),
        (2.675, 2.68),     # 半值 → 向上
        (0.995, 1.00),
        (11.246, 11.25),
        (11.244, 11.24),
        (6.497, 6.50),
    ],
)
def test_snap_to_tick_uses_half_up(raw, expected):
    assert _snap_to_tick(raw, 0.01) == pytest.approx(expected, abs=1e-9)


def test_snap_to_tick_is_idempotent_and_handles_other_ticks():
    for value in (12.35, 3.01, 0.01, 1286.0):
        snapped = _snap_to_tick(value, 0.01)
        assert _snap_to_tick(snapped, 0.01) == pytest.approx(snapped, abs=1e-12)
    # 港股 0.001 网格（同一实现按 tick 参数工作）
    assert _snap_to_tick(11.2345, 0.001) == pytest.approx(11.235, abs=1e-9)
    # 非法 tick / 非法价格原样返回
    assert _snap_to_tick(11.234, 0) == 11.234
    assert math.isnan(_snap_to_tick(float("nan"), 0.01))


def test_tick_size_for_a_share_default():
    assert _tick_size_for("600519") == 0.01
    assert _tick_size_for("300750.SZ") == 0.01


# ----------------------------------------------------------------------
# 出库前护栏：tick + 涨跌停 + 高低包络
# ----------------------------------------------------------------------


def test_finalize_snaps_and_clamps_to_board_limit():
    price_open, price_high, price_low, price_close = _finalize_display_prices(
        "600519",
        1286.004,
        1300.0,   # 超过 +10% 上限 → 裁到 1414.60 以下（此处 1286×1.1=1414.6，未越界）
        1200.0,
        1286.006,
        prev_close=1286.0,
        name="贵州茅台",
    )
    assert price_open == pytest.approx(1286.0, abs=1e-9)
    assert price_close == pytest.approx(1286.01, abs=1e-9)
    assert price_low <= min(price_open, price_close)
    assert price_high >= max(price_open, price_close)


def test_finalize_clips_beyond_limit_and_keeps_ordering():
    open_, high, low, close = _finalize_display_prices(
        "600519",
        11.00,
        13.50,   # 主板 +10%：10.00 → 上限 11.00
        8.00,    # 下限 9.00
        9.00,
        prev_close=10.0,
        name="某主板股",
    )
    assert high == pytest.approx(11.00, abs=1e-9)
    assert low == pytest.approx(9.00, abs=1e-9)
    assert high >= max(open_, close) and low <= min(open_, close)


def test_finalize_uses_target_day_listing_limit_window(monkeypatch):
    calls = []
    rates = {"2026-10-29": None, "2026-11-02": 20.0}

    def _target_rate(code, *, name=None, as_of=None):
        calls.append((code, name, as_of))
        return rates[as_of]

    monkeypatch.setattr("src.services.ohlc_forecast.price_limit_pct_for", _target_rate)
    monkeypatch.setenv("KRONOS_NEXT_DAY_CLOSE_MODE", "model")
    prices = (12.345, 13.456, 6.789, 12.567)
    exempt = _finalize_display_prices(
        "300750", *prices, prev_close=10.0, name="测试标的",
        as_of="2026-10-29", band_calibration=False,
    )
    regular = _finalize_display_prices(
        "300750", *prices, prev_close=10.0, name="测试标的",
        as_of="2026-11-02", band_calibration=False,
    )

    assert exempt == pytest.approx((12.35, 13.46, 6.79, 12.57))
    assert regular == pytest.approx((12.0, 12.0, 8.0, 12.0))
    assert calls == [
        ("300750", "测试标的", "2026-10-29"),
        ("300750", "测试标的", "2026-11-02"),
    ]


def test_finalize_respects_st_five_percent_band():
    _o, high, low, _c = _finalize_display_prices(
        "600519",
        10.00,
        12.00,
        8.00,
        10.00,
        prev_close=10.0,
        name="ST某某",
    )
    # v4 会先按中位无偏收缩，再落到 ±5% 带内：超出部分必须被裁到 10.50 / 9.50
    assert high == pytest.approx(10.50, abs=1e-9)
    assert low == pytest.approx(9.50, abs=1e-9)


def test_finalize_enforces_high_low_envelope():
    open_, high, low, close = _finalize_display_prices(
        "000001",
        11.25,
        11.20,   # high < open → 应被抬到 max(open, close)
        11.30,   # low > open → 应被压到 min(open, close)
        11.24,
        prev_close=11.27,
        name="平安银行",
    )
    assert high >= max(open_, close)
    assert low <= min(open_, close)
    assert high >= low


def test_finalize_never_fabricates_on_invalid_input():
    assert _finalize_display_prices("600519", None, 10.0, 9.0, 9.5) == (None, 10.0, 9.0, 9.5)
    o, h, low_v, c = _finalize_display_prices("600519", 10.0, float("nan"), 9.0, 9.5)
    assert o == 10.0 and low_v == 9.0 and c == 9.5 and math.isnan(h)
    assert _finalize_display_prices("600519", 10.0, 11.0, 0.0, 10.5) == (10.0, 11.0, 0.0, 10.5)


# ----------------------------------------------------------------------
# 幅度校准：高/低向昨收收缩（2026-10-15 台账调优）
# ----------------------------------------------------------------------


def test_finalize_shrinks_high_and_low_toward_prev_close(monkeypatch):
    """默认系数（high 0.7 / low 0.6）下：高/低向昨收收缩，开/收不动。

    这里关掉区间分档加宽（``KRONOS_NEXT_DAY_BAND_K=1``）以单独锁定收缩口径；
    加宽行为见下方 ``predict_ohlc`` 的用例。
    """
    monkeypatch.setenv("KRONOS_NEXT_DAY_BAND_K", "1")
    open_, high, low, close = _finalize_display_prices(
        "000001", 10.0, 11.0, 9.0, 10.0, prev_close=10.0)

    assert high == pytest.approx(10.70, abs=1e-9)  # 10 + 0.7×(11-10)
    assert low == pytest.approx(9.40, abs=1e-9)    # 10 + 0.6×(9-10)
    assert open_ == pytest.approx(10.0, abs=1e-9)
    assert close == pytest.approx(10.0, abs=1e-9)


def test_finalize_band_shrink_is_switchable(monkeypatch):
    """两个系数都可用环境变量回滚到 1.0（= 校准前行为）。"""
    monkeypatch.setenv("KRONOS_NEXT_DAY_HIGH_SHRINK", "1")
    monkeypatch.setenv("KRONOS_NEXT_DAY_LOW_SHRINK", "1")
    monkeypatch.setenv("KRONOS_NEXT_DAY_BAND_K", "1")

    _o, high, low, _c = _finalize_display_prices(
        "000001", 10.0, 11.0, 9.0, 10.0, prev_close=10.0)

    assert high == pytest.approx(11.0, abs=1e-9)
    assert low == pytest.approx(9.0, abs=1e-9)


def test_band_shrink_clamps_and_falls_back(monkeypatch):
    """非法值回退默认值；>1（放大）被夹到 1.0，避免误配置把区间外扩。"""
    from src.services.quant.jiayi_composite_score import _band_shrink

    monkeypatch.setenv("KRONOS_NEXT_DAY_LOW_SHRINK", "abc")
    assert _band_shrink("KRONOS_NEXT_DAY_LOW_SHRINK", 0.7) == 0.7
    monkeypatch.setenv("KRONOS_NEXT_DAY_LOW_SHRINK", "1.8")
    assert _band_shrink("KRONOS_NEXT_DAY_LOW_SHRINK", 0.7) == 1.0
    monkeypatch.setenv("KRONOS_NEXT_DAY_LOW_SHRINK", "-1")
    assert _band_shrink("KRONOS_NEXT_DAY_LOW_SHRINK", 0.7) == 0.0


def test_finalize_shrink_never_breaks_envelope():
    """收缩后若高/低越过开收盘，仍以 OHLC 物理一致为准（不产生非法四价）。"""
    open_, high, low, close = _finalize_display_prices(
        "000001", 10.90, 10.95, 9.00, 10.92, prev_close=10.0)

    assert high >= max(open_, close)
    assert low <= min(open_, close)
    assert high >= low


def test_finalize_band_calibration_can_be_skipped_per_source(monkeypatch):
    """面板档必须跳过幅度校准：分层实测其最优方向与引擎档相反（收缩会让它变差）。"""
    # 单独验证「收缩开关」：关掉分档加宽，避免涨跌停裁剪把 A/B 差异吞掉
    monkeypatch.setenv("KRONOS_NEXT_DAY_BAND_K", "1")
    open_, high, low, close = _finalize_display_prices(
        "000001", 10.0, 11.0, 9.0, 10.0, prev_close=10.0, band_calibration=False)

    # 未收缩：高/低保持模型原值，只做吸附与包络
    assert high == pytest.approx(11.0, abs=1e-9)
    assert low == pytest.approx(9.0, abs=1e-9)
    assert open_ == pytest.approx(10.0, abs=1e-9)
    assert close == pytest.approx(10.0, abs=1e-9)

    # 默认（引擎档口径）同一输入会被收缩，两者必须不同——否则说明开关没接上
    _o2, high2, low2, _c2 = _finalize_display_prices(
        "000001", 10.0, 11.0, 9.0, 10.0, prev_close=10.0)
    assert high2 < high and low2 > low


# ----------------------------------------------------------------------
# 2026-10-29 调优开关（D1 收盘口径 / D2 振幅地板 / D4 分档宽度）
# ----------------------------------------------------------------------


def test_finalize_close_mode_anchor_and_blend(monkeypatch):
    """D1：收盘可切 anchor（直接取昨收）/ blend（模型与昨收各半），默认 model 不变。"""
    args = ("000001", 10.0, 10.6, 9.6, 10.4)

    monkeypatch.setenv("KRONOS_NEXT_DAY_CLOSE_MODE", "anchor")
    monkeypatch.setenv("KRONOS_NEXT_DAY_BAND_K", "1")
    _o, _h, _l, close_anchor = _finalize_display_prices(*args, prev_close=10.0)

    monkeypatch.setenv("KRONOS_NEXT_DAY_CLOSE_MODE", "blend")
    _o2, _h2, _l2, close_blend = _finalize_display_prices(*args, prev_close=10.0)

    monkeypatch.setenv("KRONOS_NEXT_DAY_CLOSE_MODE", "model")
    _o3, _h3, _l3, close_model = _finalize_display_prices(*args, prev_close=10.0)

    assert close_anchor == pytest.approx(10.00, abs=1e-9)
    assert close_blend == pytest.approx(10.20, abs=1e-9)   # 10 + 0.5×(10.4−10)
    assert close_model == pytest.approx(10.40, abs=1e-9)
    # 非法值回退 model，不会把收盘打回昨收
    monkeypatch.setenv("KRONOS_NEXT_DAY_CLOSE_MODE", "whatever")
    assert _finalize_display_prices(*args, prev_close=10.0)[3] == pytest.approx(10.40, abs=1e-9)


def test_finalize_high_low_floors_are_switchable(monkeypatch):
    """D2：高低振幅地板只撑开、不压缩；默认 0 = 关闭。"""
    monkeypatch.setenv("KRONOS_NEXT_DAY_BAND_K", "1")
    monkeypatch.setenv("KRONOS_NEXT_DAY_HIGH_SHRINK", "1")
    monkeypatch.setenv("KRONOS_NEXT_DAY_LOW_SHRINK", "1")

    _o, high_off, low_off, _c = _finalize_display_prices(
        "000001", 10.0, 10.05, 9.98, 10.0, prev_close=10.0)
    assert high_off == pytest.approx(10.05, abs=1e-9)
    assert low_off == pytest.approx(9.98, abs=1e-9)

    monkeypatch.setenv("KRONOS_NEXT_DAY_HIGH_FLOOR_PCT", "2.0")
    monkeypatch.setenv("KRONOS_NEXT_DAY_LOW_FLOOR_PCT", "1.5")
    _o2, high_on, low_on, _c2 = _finalize_display_prices(
        "000001", 10.0, 10.05, 9.98, 10.0, prev_close=10.0)
    assert high_on == pytest.approx(10.20, abs=1e-9)   # 地板 10×(1+2%)
    assert low_on == pytest.approx(9.85, abs=1e-9)     # 地板 10×(1−1.5%)
    assert high_on > high_off and low_on < low_off


def test_finalize_floor_keeps_off_tick_and_limit_ordering(monkeypatch):
    """地板向上/向下取整后仍落在报价网格外沿，且不越过涨跌停。"""
    monkeypatch.setenv("KRONOS_NEXT_DAY_BAND_K", "1")
    monkeypatch.setenv("KRONOS_NEXT_DAY_HIGH_SHRINK", "1")
    monkeypatch.setenv("KRONOS_NEXT_DAY_LOW_SHRINK", "1")
    monkeypatch.setenv("KRONOS_NEXT_DAY_HIGH_FLOOR_PCT", "2.0")
    monkeypatch.setenv("KRONOS_NEXT_DAY_LOW_FLOOR_PCT", "1.5")

    _o, high, low, _c = _finalize_display_prices(
        "000001", 10.0, 10.05, 9.98, 10.0, prev_close=10.0)
    assert _snap_to_tick(high, 0.01) == pytest.approx(high, abs=1e-9)
    assert _snap_to_tick(low, 0.01) == pytest.approx(low, abs=1e-9)
    assert high >= 10.20 - 1e-9 and low <= 9.85 + 1e-9

    # ST 5% 带：地板 2% / 1.5% 仍在上限 10.50 / 下限 9.50 之内
    _o2, high_st, low_st, _c2 = _finalize_display_prices(
        "000001", 10.0, 10.05, 9.98, 10.0, prev_close=10.0, name="ST某某")
    assert high_st <= 10.50 + 1e-9 and low_st >= 9.50 - 1e-9


def test_band_mode_bucket_tables(monkeypatch):
    """v4 复用 v3 加宽底座，末端再做点估计重标定；v3 / legacy / v2 可回滚。"""
    from src.services.quant.jiayi_composite_score import (
        _amplitude_bucket_k,
        _amplitude_bucket_ks,
    )

    assert _amplitude_bucket_k(2.5, "legacy") == pytest.approx(2.0)
    assert _amplitude_bucket_k(2.5, "v2") == pytest.approx(1.20)
    assert _amplitude_bucket_k(4.0, "v2") == pytest.approx(1.15)
    assert _amplitude_bucket_k(8.0, "v2") == pytest.approx(1.0)
    # v3：按加宽前宽度分四档，高点倍数大于低点（旧口径，保留回滚）
    assert _amplitude_bucket_ks(2.5, "v3") == (5.0, 2.5)
    assert _amplitude_bucket_ks(4.0, "v3") == (4.5, 1.5)
    assert _amplitude_bucket_ks(6.0, "v3") == (3.5, 1.5)
    assert _amplitude_bucket_ks(8.0, "v3") == (2.5, 1.8)
    # v4：加宽底座恒等于 v3，且不受 BAND_SCALE 缩放（否则 scale=0 会把校准静默关掉）
    assert _amplitude_bucket_ks(2.5, "v4") == (5.0, 2.5)
    assert _amplitude_bucket_ks(8.0, "v4") == (2.5, 1.8)
    monkeypatch.setenv("KRONOS_NEXT_DAY_BAND_SCALE", "0.0")
    assert _amplitude_bucket_ks(2.5, "v4") == (5.0, 2.5)
    assert _amplitude_bucket_ks(2.5, "v3") == (1.0, 1.0)      # 回滚口径仍吃 scale
    monkeypatch.delenv("KRONOS_NEXT_DAY_BAND_SCALE", raising=False)
    # 非法宽度回中性值
    assert _amplitude_bucket_ks(0, "v4") == (1.0, 1.0)
    assert _amplitude_bucket_ks("bad", "v4") == (1.0, 1.0)
    # 环境变量切口径；非法值回默认 v4（即 v3 加宽底座）
    monkeypatch.setenv("KRONOS_NEXT_DAY_BAND_MODE", "legacy")
    assert _amplitude_bucket_ks(2.5) == (2.0, 2.0)
    monkeypatch.setenv("KRONOS_NEXT_DAY_BAND_MODE", "unknown")
    assert _amplitude_bucket_ks(2.5) == (5.0, 2.5)


def test_point_calibration_is_side_specific_and_mode_scoped(monkeypatch):
    """v4 点估计重标定：高/低各自按「离锚点距离」分桶，非 v4 口径不动价。"""
    from src.services.quant.jiayi_composite_score import apply_point_calibration

    monkeypatch.delenv("KRONOS_NEXT_DAY_BAND_MODE", raising=False)
    # 近端（<2%）：轻微收缩，避免把有效信息抹平
    assert apply_point_calibration(10.15, 9.85, 10.0) == pytest.approx((10.135, 9.8995))
    # 中端（2~5%）：低点显著抬高（原口径系统性偏深），高点小幅回落
    high, low = apply_point_calibration(10.40, 9.60, 10.0)
    assert high == pytest.approx(10.352)
    assert low == pytest.approx(9.876)
    # 远端（>=5%）：模型外扩基本属于噪声，强收缩回锚点附近
    high, low = apply_point_calibration(10.80, 9.20, 10.0)
    assert high == pytest.approx(10.16)
    assert low == pytest.approx(9.80)
    # 非法输入不臆造；回滚口径不做重标定
    assert apply_point_calibration(10.2, 9.8, None) == (10.2, 9.8)
    assert apply_point_calibration(None, 9.8, 10.0) == (None, 9.8)
    assert apply_point_calibration(10.40, 9.60, 10.0, mode="v3") == (10.40, 9.60)


def test_finalize_v3_widens_high_more_than_low(monkeypatch):
    """v3 非对称加宽落地：同一输入下高点比低点扩得更多，且比 legacy 更宽。"""
    from src.services.quant.jiayi_composite_score import _finalize_display_prices

    monkeypatch.setenv("KRONOS_NEXT_DAY_HIGH_SHRINK", "1")
    monkeypatch.setenv("KRONOS_NEXT_DAY_LOW_SHRINK", "1")

    monkeypatch.setenv("KRONOS_NEXT_DAY_BAND_MODE", "legacy")
    _o1, high_legacy, low_legacy, _c1 = _finalize_display_prices(
        "000001", 10.0, 10.05, 9.95, 10.0, prev_close=10.0)

    monkeypatch.setenv("KRONOS_NEXT_DAY_BAND_MODE", "v3")
    _o2, high_v3, low_v3, _c2 = _finalize_display_prices(
        "000001", 10.0, 10.05, 9.95, 10.0, prev_close=10.0)

    assert high_v3 > high_legacy > 10.0
    assert low_v3 < low_legacy < 10.0
    # 高点扩 5x、低点扩 2.5x（加宽前宽度 1% < 3% 档）
    assert high_v3 == pytest.approx(10.25, abs=0.01)
    assert low_v3 == pytest.approx(9.88, abs=0.02)


def test_finalize_records_pre_band_meta(monkeypatch):
    """出库时必须把「加宽前宽度 + 生效口径」透出，供台账落库与 walk-forward 复核。"""
    from src.services.quant.jiayi_composite_score import _finalize_display_prices

    monkeypatch.setenv("KRONOS_NEXT_DAY_HIGH_SHRINK", "1")
    monkeypatch.setenv("KRONOS_NEXT_DAY_LOW_SHRINK", "1")
    monkeypatch.setenv("KRONOS_NEXT_DAY_BAND_MODE", "v3")
    meta: dict = {}
    _finalize_display_prices(
        "000001", 10.0, 10.05, 9.95, 10.0, prev_close=10.0, band_meta_out=meta,
    )
    # 加宽前幅度 1%（<3% 档），口径为当前生效表
    assert meta["band_mode"] == "v3"
    assert meta["band_width_pre_pct"] == pytest.approx(1.0, abs=0.02)

    # 单一倍数覆盖口径要如实标注 override
    monkeypatch.setenv("KRONOS_NEXT_DAY_BAND_K", "2.0")
    meta_override: dict = {}
    _finalize_display_prices(
        "000001", 10.0, 10.05, 9.95, 10.0, prev_close=10.0, band_meta_out=meta_override,
    )
    assert meta_override["band_mode"] == "override"
    assert meta_override["band_width_pre_pct"] == pytest.approx(1.0, abs=0.02)

    # 未做加宽（面板档 / 新股先验）不写口径，落库即为 NULL
    monkeypatch.delenv("KRONOS_NEXT_DAY_BAND_K", raising=False)
    meta_panel: dict = {}
    _finalize_display_prices(
        "000001", 10.0, 10.05, 9.95, 10.0, prev_close=10.0,
        band_calibration=False, band_meta_out=meta_panel,
    )
    assert meta_panel == {}


# ----------------------------------------------------------------------
# 展示口径：优先校准四价（可交易），原始值仍保留
# ----------------------------------------------------------------------


def _stub_summary() -> dict:
    return {
        "last_close": 11.27,
        "next_day_open": 11.26,
        "next_day_high": 11.33,
        "next_day_low": 11.13,
        "next_day_close": 11.25,
        "next_day_raw_open": 11.256,
        "next_day_raw_high": 11.332,
        "next_day_raw_low": 11.128,
        "next_day_raw_close": 11.254,
        "next_day_model_raw_open": 11.256,
        "next_day_model_raw_high": 11.332,
        "next_day_model_raw_low": 11.128,
        "next_day_model_raw_close": 11.254,
        "next_day_confidence": 61.0,
        "next_day_prob_up": 0.57,
    }


def _patch_engine(monkeypatch, summary: dict):
    import src.services.kronos.deterministic as det

    monkeypatch.setattr(
        det,
        "deterministic_forecast",
        lambda code, **kwargs: {
            "success": True,
            "summary": summary,
            "as_of_date": "2026-10-15",
            "next_trading_date": "2026-10-16",
        },
    )


def test_predict_ohlc_prefers_calibrated_and_stays_tradable(monkeypatch):
    _patch_engine(monkeypatch, _stub_summary())

    out = predict_ohlc("000001", tier="engine")

    assert out is not None
    assert out["open"] == pytest.approx(11.26, abs=1e-9)
    # 高/低先按默认系数(0.7/0.6)向昨收 11.27 收缩 → 11.31 / 11.19；
    # 收缩后区间宽度 1.06%（<3% 档）→ v3 加宽底座 ×5.0 / ×2.5 → 11.47 / 11.07；
    # v4 末端点估计重标定（两侧距离均 1.77%，<2% 档）→ ×0.90 / ×0.67 → 11.45 / 11.14
    assert out["high"] == pytest.approx(11.45, abs=1e-9)
    assert out["low"] == pytest.approx(11.14, abs=1e-9)
    assert out["close"] == pytest.approx(11.25, abs=1e-9)
    # 可成交概率随低点深度给出（0~1），用于给「低-收」信号打折
    assert 0.0 < out["fill_prob"] <= 1.0
    for key in ("open", "high", "low", "close"):
        assert _snap_to_tick(out[key], 0.01) == pytest.approx(out[key], abs=1e-9), key
    assert out["high"] >= max(out["open"], out["close"])
    assert out["low"] <= min(out["open"], out["close"])
    # 原始值与校准值仍完整保留，供归因/回滚
    assert out["model_raw_close"] == pytest.approx(11.254, abs=1e-9)
    assert out["raw_close"] == pytest.approx(11.254, abs=1e-9)
    assert out["calibrated_close"] == pytest.approx(11.25, abs=1e-9)


def test_predict_ohlc_falls_back_to_raw_when_calibrated_missing(monkeypatch):
    summary = _stub_summary()
    for key in ("next_day_open", "next_day_high", "next_day_low", "next_day_close"):
        summary.pop(key)
    _patch_engine(monkeypatch, summary)

    out = predict_ohlc("000001", tier="engine")

    assert out is not None
    # 回退到路径原始值，但仍必须过 tick 吸附与包络
    assert out["open"] == pytest.approx(11.26, abs=1e-9)
    assert out["close"] == pytest.approx(11.25, abs=1e-9)
    for key in ("open", "high", "low", "close"):
        assert _snap_to_tick(out[key], 0.01) == pytest.approx(out[key], abs=1e-9), key


def test_predict_ohlc_clamps_prices_beyond_limit(monkeypatch):
    summary = _stub_summary()
    summary.update(
        {
            "last_close": 10.0,
            "next_day_open": 10.99,
            "next_day_high": 12.60,   # 远超 +10% 上限 11.00
            "next_day_low": 7.90,     # 低于 -10% 下限 9.00
            "next_day_close": 10.50,
        }
    )
    _patch_engine(monkeypatch, summary)

    out = predict_ohlc("600519", tier="engine")

    assert out is not None
    assert out["high"] <= 11.00 + 1e-9
    assert out["low"] >= 9.00 - 1e-9


def test_predict_ohlc_panel_tier_skips_band_calibration(monkeypatch):
    """面板档（Kronos 采样路径）不做高/低收缩：分层实测其最优方向与引擎档相反。"""
    summary = _stub_summary()
    _patch_engine(monkeypatch, summary)   # 引擎档同源输入，便于 A/B

    def _panel(code, **kwargs):
        return {
            "success": True,
            "summary": dict(summary),
            "as_of_date": "2026-10-15",
            "next_trading_date": "2026-10-16",
        }

    import src.services.kronos.service as kronos_service

    monkeypatch.setattr(kronos_service.forecast_service, "forecast_klines", _panel)

    out = predict_ohlc("000001", tier="panel")

    assert out is not None
    assert out["source"] == "panel"
    # 面板档：高/低保持原值（仅吸附到 0.01 网格），不向昨收收缩
    assert out["high"] == pytest.approx(11.33, abs=1e-9)
    assert out["low"] == pytest.approx(11.13, abs=1e-9)
    # 与引擎档口径对照：同一份输入，引擎档先收缩(11.31 / 11.19)、v3 加宽(11.47 / 11.07)，
    # 再由 v4 末端重标定回 (11.45 / 11.14)
    engine_out = predict_ohlc("000001", tier="engine")
    assert engine_out is not None
    assert engine_out["source"] != "panel"
    assert engine_out["high"] == pytest.approx(11.45, abs=1e-9)
    assert engine_out["low"] == pytest.approx(11.14, abs=1e-9)


def test_estimate_fill_prob_bounds_and_depth_decay():
    """可成交概率：跳空低点最易成交，挂得越深概率越低，尾部保守。"""
    from src.services.quant.jiayi_composite_score import estimate_fill_prob

    assert estimate_fill_prob(None) is None
    assert estimate_fill_prob(float("nan")) is None
    assert estimate_fill_prob(-0.5) == pytest.approx(0.90)
    assert estimate_fill_prob(0.5) == pytest.approx(0.491)
    assert estimate_fill_prob(2.5) == pytest.approx(0.422)
    assert estimate_fill_prob(4.5) == pytest.approx(0.18)
    assert estimate_fill_prob(20.0) == pytest.approx(0.18)
    assert estimate_fill_prob(0.5) > estimate_fill_prob(3.5) > estimate_fill_prob(7.5)
