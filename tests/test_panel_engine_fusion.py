# -*- coding: utf-8 -*-
"""方案 D（面板 ↔ 引擎相互辅助融合）回归测试。

锁定契约：
- 同向且背离 ≤ 阈值 → 按 panel_weight 加权平均（aligned_weighted）；
- 背离 > 阈值（或方向相反）→ 面板为基向引擎回拉 λ（divergent_panel_pull）；
- 任何分支都保证 low ≤ open/close ≤ high，并按涨跌停裁剪；
- 两档缺一 → ok=False，调用方不展示。
"""

from __future__ import annotations

from src.services.quant.next_day_fusion import fuse_panel_engine


def _prices(open_, high, low, close):
    return {"open": open_, "high": high, "low": low, "close": close}


def test_aligned_uses_weighted_average():
    # 001231 农心科技 真实样例（10-13 → 10-14）
    panel = _prices(25.53, 25.90, 24.69, 24.69)
    engine = _prices(25.075, 25.291, 24.195, 24.738)

    res = fuse_panel_engine(panel=panel, engine=engine, prev_close=25.087, limit_rate=0.1)

    assert res["ok"] is True
    assert res["consistency"] == "aligned"
    assert res["mode"] == "aligned_weighted"
    # 0.6 面板 + 0.4 引擎
    assert res["fused_open"] == 25.348
    assert res["fused_high"] == 25.656
    assert res["fused_low"] == 24.492
    assert res["fused_close"] == 24.709
    assert res["clipped"] is False
    assert res["base_source"] == "panel_engine_fusion"
    # 四价有序
    assert res["fused_low"] <= res["fused_open"] <= res["fused_high"]
    assert res["fused_low"] <= res["fused_close"] <= res["fused_high"]


def test_divergent_pulls_panel_toward_engine():
    panel = _prices(30.0, 31.0, 29.0, 30.0)     # 相对前收 +20%（面板看多）
    engine = _prices(25.0, 25.5, 24.5, 24.0)    # 相对前收 -4%（引擎看空）

    res = fuse_panel_engine(panel=panel, engine=engine, prev_close=25.0, limit_rate=0.1)

    assert res["consistency"] == "divergent"
    assert res["mode"] == "divergent_panel_pull"
    # λ=0.3：面板收 30 → 30 - 0.3*(30-24) = 28.2，但超过 +10% 上限（27.5）→ 被裁剪
    assert res["fused_close"] == 27.5
    assert res["clipped"] is True
    assert res["fused_high"] <= 25.0 * 1.1 + 1e-9
    assert res["fused_low"] >= 25.0 * 0.9 - 1e-9


def test_divergent_within_limits_pulls_proportionally():
    panel = _prices(25.4, 25.6, 24.6, 25.4)   # +1.6%
    engine = _prices(24.0, 24.3, 23.7, 24.1)  # -3.6% → 方向相反、背离超阈值
    res = fuse_panel_engine(panel=panel, engine=engine, prev_close=25.0, limit_rate=0.1)
    assert res["mode"] == "divergent_panel_pull"
    # 25.4 - 0.3*(25.4-24.1) = 25.01，未触发裁剪
    assert res["fused_close"] == 25.01
    assert res["clipped"] is False


def test_same_direction_but_large_divergence_is_divergent():
    panel = _prices(25.5, 26.0, 24.5, 25.4)   # +1.6%
    engine = _prices(24.0, 24.3, 23.7, 24.1)  # -3.6% → 方向相反
    res = fuse_panel_engine(panel=panel, engine=engine, prev_close=25.0)
    assert res["mode"] == "divergent_panel_pull"
    assert res["consistency"] == "divergent"


def test_missing_tier_returns_not_ok():
    res = fuse_panel_engine(panel=None, engine=_prices(1, 1, 1, 1), prev_close=None)
    assert res["ok"] is False
    assert res["reason"] == "missing_panel_or_engine"


def test_per_price_diff_and_params_reported():
    panel = _prices(10.0, 11.0, 9.0, 10.5)
    engine = _prices(10.2, 10.9, 8.8, 10.4)
    res = fuse_panel_engine(
        panel=panel, engine=engine, prev_close=10.0, panel_weight=0.5, divergence_tol_pct=5.0
    )
    assert res["panel_weight"] == 0.5
    assert res["divergence_tol_pct"] == 5.0
    assert res["per_price_diff"] == {"open": 0.2, "high": 0.1, "low": 0.2, "close": 0.1}
