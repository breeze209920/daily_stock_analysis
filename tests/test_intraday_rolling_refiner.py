# -*- coding: utf-8 -*-
"""滚动 walk-forward 在线参数迭代的契约测试（无未来函数 / 单步有界 / 可注入）。"""

from __future__ import annotations

import json
from typing import Any, Dict, List

import pytest

from src.services import intraday_rolling_refiner as rr


def _row(day: int, *, narrow: bool = False, shift: float = 0.0) -> Dict[str, Any]:
    """合成一条留痕：actual 固定，narrow=True 时预测高低比实际窄 5%。"""
    ah, al, ac, last = 11.0, 9.0, 10.4, 10.0
    ph, pl = (ah * 0.95, al * 1.05) if narrow else (ah, al)
    return {
        "trade_date": "2026-01-%02d" % day, "checkpoint": "1030",
        "last": last, "prev_close": 10.0,
        "dyn_open": 10.0, "dyn_high": ph + shift, "dyn_low": pl + shift,
        "dyn_close": 10.2 - 0.3 * shift, "remaining_extent": 0.3,
        "actual_open": 10.0, "actual_high": ah, "actual_low": al, "actual_close": ac,
    }


def _rows(days: int, *, narrow_until: int = 0, codes: int = 8) -> List[Dict[str, Any]]:
    return [_row(d, narrow=(d <= narrow_until), shift=(i % 3) * 0.01)
            for d in range(1, days + 1) for i in range(codes)]


def test_default_params_equal_original_prediction():
    """默认参数必须严格等价于「未修正」，保证注入开关关闭时行为不变。"""
    r = _row(1, narrow=True)
    out = rr.refine_row(r)
    assert out["high"] == r["dyn_high"] and out["low"] == r["dyn_low"]
    assert out["close"] == r["dyn_close"]
    assert out["extent_scale"] == 1.0 and out["close_blend"] == 0.0
    m = rr.evaluate([r])
    assert m["cover_pct"] == 0.0
    assert m["n"] == 1


def test_refine_uses_only_visible_fields():
    r = _row(1, narrow=True)
    before = dict(r)
    rr.refine_row(r, {"extent_gain": 1.0, "close_blend": 0.5})
    assert r == before                       # 不改写输入
    out = rr.refine_row(r, {"extent_gain": 1.0, "close_blend": 0.5})
    assert out["high"] >= r["dyn_high"] and out["low"] <= r["dyn_low"]
    assert out["extent_scale"] <= 1.60
    assert out["close"] <= max(r["dyn_close"], r["last"])


def test_bounds_clamp():
    p = rr._clamp_params({"extent_gain": 99, "extent_target_pct": -5,
                          "close_blend": -1, "close_blend_cond": 0.9})
    assert p == {"extent_gain": 2.0, "extent_target_pct": 3.0,
                 "close_blend": 0.0, "close_blend_cond": 0.5,
                 "close_blend_chg": 0.0}
    assert rr._clamp_params({"close_blend": 9})["close_blend"] == rr.MAX_CLOSE_BLEND
    assert rr.MAX_CLOSE_BLEND > 1.0     # 允许趋势外推


def test_no_lookahead_fit_only_past_rows(monkeypatch):
    """调参时拟合集只能含「当前日之前」的留痕，且随交易日单调增长。"""
    seen: List[set] = []
    original = rr._fit_loss

    def spy(rows, params):
        seen.append({str(r["trade_date"]) for r in rows})
        return original(rows, params)

    monkeypatch.setattr(rr, "_fit_loss", spy)
    out = rr.rolling_walk_forward(_rows(15), window=None, min_fit=50)
    assert seen and out["trading_days"] == 15
    all_dates = {r["trade_date"] for r in _rows(15)}
    assert max(seen[0]) < max(all_dates)            # 首轮拟合不含最后一日
    assert all(s <= all_dates for s in seen)
    sizes = [len(s) for s in seen]
    assert sizes == sorted(sizes)                   # 历史只增不减
    assert max(seen[-1]) < max(all_dates)           # 末轮拟合仍不含最后一日
    assert out["method"].startswith("rolling_walk_forward_no_lookahead")


def test_single_step_bounded_params():
    out = rr.rolling_walk_forward(_rows(20, narrow_until=10), min_fit=50)
    daily = out["daily_tail"]
    assert daily
    for snap in daily:
        for key, (lo, hi) in rr._BOUNDS.items():
            assert lo <= snap[key] <= hi
    assert out["final_params"] == rr._clamp_params(out["final_params"])
    assert out["neighborhood"] == len(rr._NEIGHBORHOOD)


def test_rolling_improves_threshold_loss():
    rows = _rows(20, narrow_until=20)
    out = rr.rolling_walk_forward(rows, min_fit=50)
    assert out["adjusted"]["loss"] < out["baseline"]["loss"]
    assert out["improved"] is True
    assert out["delta"]["loss"] < 0
    assert out["adjusted"]["high_low_mape_pct"] < out["baseline"]["high_low_mape_pct"]


def test_too_few_days_returns_reason():
    out = rr.rolling_walk_forward(_rows(1))
    assert out["final_params"] == rr.DEFAULT_PARAMS
    assert "交易日不足" in out["reason"]


def test_to_adjustment_is_visible_only_and_bounded():
    quote = {"last": 10.0, "high": 10.4, "low": 9.7}
    adj = rr.to_adjustment({"extent_gain": 1.2, "close_blend": 0.6,
                            "close_blend_cond": 0.3}, quote, {"close": 10.3})
    assert adj["source"] == "rolling_walk_forward"
    assert 1.0 <= adj["extent_scale"] <= 1.60
    # 漂移不再在迭代层硬截断到 ±0.8：由热路径 config.max_close_drift_pct 裁量，
    # 保证与离线回放口径一致（默认 0.8，开启滚动注入时放宽）。
    assert -3.0 <= adj["close_drift_pct"] <= 3.0
    assert 0.0 <= adj["close_blend"] <= rr.MAX_CLOSE_BLEND
    assert rr.to_adjustment({}, {"price": None})["source"] == "rolling_unavailable"


def test_current_params_reads_json_and_caches(monkeypatch, tmp_path):
    path = tmp_path / "refiner.json"
    path.write_text(json.dumps({"final_params": {"close_blend": 0.4, "extent_gain": 9}}),
                    encoding="utf-8")
    monkeypatch.setenv("INTRADAY_REALTIME_ROLLING_PARAMS", str(path))
    rr._PARAMS_CACHE.update({"ts": 0.0, "value": None})
    p = rr.current_params()
    assert p["close_blend"] == 0.4 and p["extent_gain"] == 2.0   # 有界截断
    path.write_text(json.dumps({"final_params": {"close_blend": 0.7}}), encoding="utf-8")
    assert rr.current_params()["close_blend"] == pytest.approx(0.4)  # 60s 缓存
    rr._PARAMS_CACHE.update({"ts": 0.0, "value": None})               # 清缓存后读新路径
    assert rr.current_params(str(tmp_path / "missing.json")) is None


def test_pipeline_injection_is_opt_in(monkeypatch):
    """开关注入生效且默认关闭时链路不变。"""
    from src.services.intraday_realtime_pipeline import RealtimePipelineConfig, run_realtime_pipeline

    q = {"last": 40.57, "open": 38.57, "high": 41.80, "low": 38.26,
         "prev_close": 39.68, "vwap": 40.10, "volume": 1234567,
         "amount": 5e7, "progress": 0.8, "quote_age_ms": 3000}
    pred = {"open": 38.57, "high": 42.45, "low": 36.52,
            "close": 42.17, "prev_close": 39.68}
    base = run_realtime_pipeline(quote=q, prediction=pred, stock_code="600000")
    on = run_realtime_pipeline(
        quote=q, prediction=pred, stock_code="600000",
        config=RealtimePipelineConfig(rolling_params={"close_blend": 0.4}))
    assert base["adjustment"]["close_drift_pct"] != on["adjustment"]["close_drift_pct"]
    assert on["risk"]["passed"] is True
    assert on["budget_ok"] is True
    predict_stage = next(s for s in on["stages"] if s["key"] == "predict")
    assert "滚动迭代注入" in predict_stage["detail"]
    assert "滚动迭代未启用" in next(
        s for s in base["stages"] if s["key"] == "predict")["detail"]


# --- v3：可见放大预算 + 动量条件化趋势外推 ----------------------------------

def test_visible_extent_budget_covers_closed_rows():
    """method=closed 行 remaining_extent=NULL 时，用已实现极值到最新价的距离补预算。"""
    r = _row(1, narrow=True)
    r["remaining_extent"] = None
    plain = rr.refine_row(r, {"extent_gain": 0.0})
    widened = rr.refine_row(r, {"extent_gain": 1.0, "extent_target_pct": 6.0})
    assert plain["extent_scale"] == 1.0
    assert widened["extent_scale"] > 1.0          # 无预算行也能被修正
    assert widened["high"] > r["dyn_high"] and widened["low"] < r["dyn_low"]
    # 可见替代量 = max(dyn_high-last, last-dyn_low)，不含任何 actual_* 信息
    visible = max(r["dyn_high"] - r["last"], r["last"] - r["dyn_low"])
    assert widened["high"] == pytest.approx(r["dyn_high"] + visible * (widened["extent_scale"] - 1))


def test_no_visible_budget_is_noop():
    r = _row(1, narrow=False)
    r["remaining_extent"] = None
    r["dyn_high"] = r["dyn_low"] = r["last"]
    out = rr.refine_row(r, {"extent_gain": 2.0})
    assert out["extent_scale"] >= 1.0
    assert out["high"] == r["dyn_high"] and out["low"] == r["dyn_low"]


def test_trend_extrapolation_and_momentum_conditioning():
    """beta>1 允许向最新价方向外推；|chg| 越大修正越强（趋势延续）。"""
    r = _row(1)
    calm = rr.refine_row(r, {"close_blend": 0.4, "close_blend_chg": 0.4})
    r["last"] = 10.6                      # 当日 +6%，动量强
    strong = rr.refine_row(r, {"close_blend": 0.4, "close_blend_chg": 0.4})
    assert strong["close_blend"] > calm["close_blend"]
    assert strong["close_blend"] <= rr.MAX_CLOSE_BLEND
    # 外推：dyn_close 低于 last 时，修正后收盘可越过 last
    r["dyn_close"] = 10.2
    out = rr.refine_row(r, {"close_blend": 1.2})
    assert out["close"] > r["last"]
    assert out["close_blend"] == pytest.approx(1.2)


def test_to_adjustment_momentum_matches_replay():
    """热路径折算与离线回放同口径：chg 与可见 ext_pct 都只用行情字段。"""
    quote = {"last": 40.57, "high": 41.80, "low": 38.26, "prev_close": 39.68}
    p = {"close_blend": 0.4, "close_blend_chg": 0.3}
    adj = rr.to_adjustment(p, quote, {"close": 42.17})
    replay = rr.refine_row(
        {"last": quote["last"], "prev_close": quote["prev_close"],
         "dyn_high": quote["high"], "dyn_low": quote["low"], "dyn_close": 42.17,
         "remaining_extent": max(quote["high"] - quote["last"], quote["last"] - quote["low"])},
        p)
    assert adj["close_blend"] == pytest.approx(replay["close_blend"], abs=0.0001)
    assert "close_blend" in adj and adj["source"] == "rolling_walk_forward"


def test_pipeline_drift_bound_is_opt_in(monkeypatch):
    """默认 ±0.8% 边界不变；仅显式配置时放宽，且仍受 config 边界约束。"""
    from src.services.intraday_realtime_pipeline import RealtimePipelineConfig, run_realtime_pipeline

    q = {"last": 40.57, "open": 38.57, "high": 41.80, "low": 38.26,
         "prev_close": 39.68, "vwap": 40.10, "volume": 1234567,
         "amount": 5e7, "progress": 0.8, "quote_age_ms": 3000}
    pred = {"open": 38.57, "high": 42.45, "low": 36.52,
            "close": 42.17, "prev_close": 39.68}
    params = {"close_blend": 0.4, "close_blend_chg": 0.4}
    strict = run_realtime_pipeline(
        quote=q, prediction=pred, stock_code="600000",
        config=RealtimePipelineConfig(rolling_params=params))
    loose = run_realtime_pipeline(
        quote=q, prediction=pred, stock_code="600000",
        config=RealtimePipelineConfig(rolling_params=params, max_close_drift_pct=2.0))
    assert abs(strict["adjustment"]["close_drift_pct"]) <= 0.8
    assert abs(loose["adjustment"]["close_drift_pct"]) <= 2.0
    assert abs(loose["adjustment"]["close_drift_pct"]) > abs(strict["adjustment"]["close_drift_pct"])
    assert strict["risk"]["passed"] is True and loose["risk"]["passed"] is True
    assert strict["budget_ok"] is True and loose["budget_ok"] is True
