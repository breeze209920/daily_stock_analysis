# -*- coding: utf-8 -*-
"""分层参数迭代（checkpoint 分层 + 时间切分 OOS 护栏）契约测试。"""

from __future__ import annotations

from typing import Any, Dict, List

from src.services.intraday_accuracy_monitor import (
    STANDARDS,
    _apply_overall_guard,
    _layer_metrics,
    _regime_hint,
    layered_calibration,
)


def _row(day: int, ck: str, *, narrow: bool = False, code: str = "600000") -> Dict[str, Any]:
    """构造一行留痕：actual 固定，narrow=True 时预测高低比实际窄 5%。"""
    ah, al, last = 11.0, 9.0, 10.0
    ph, pl = (ah * 0.95, al * 1.05) if narrow else (ah, al)
    return {
        "trade_date": "2026-01-%02d" % day,
        "checkpoint": ck, "stock_code": code,
        "dyn_open": 10.0, "dyn_high": ph, "dyn_low": pl, "dyn_close": 10.2,
        "actual_open": 10.0, "actual_high": ah, "actual_low": al, "actual_close": 10.3,
        "prev_close": 10.0, "last": last, "remaining_extent": ah * 0.10,
    }


def _rows(days: int, layers: Dict[str, bool]) -> List[Dict[str, Any]]:
    return [_row(d, ck, narrow=narrow, code="%06d" % (600000 + i))
            for d in range(1, days + 1)
            for i, (ck, narrow) in enumerate(layers.items())]


def test_scale_one_equals_original_prediction():
    """scale=1.0 必须严格等于台账真实预测，不另造基线（与 accuracy 口径一致）。"""
    row = _row(1, "1000", narrow=True)
    m = _layer_metrics([row], 1.0)
    assert m["n"] == 1
    assert m["cover_pct"] == 0.0                      # 预测高 10.45 < 实际 11
    assert m["high_low_mape_pct"] == (0.55 / 11 * 100 + 0.45 / 9 * 100) / 2
    wider = _layer_metrics([row], 1.6)
    assert wider["cover_pct"] == 100.0                # 外扩 0.06*11=0.66 → 11.11 ≥ 11
    assert wider["high_low_mape_pct"] < m["high_low_mape_pct"]


def test_insufficient_samples_never_tunes():
    out = layered_calibration([_row(1, "1000")])
    assert out["applied"] is False
    assert out["adopted"] == {}
    assert "样本不足" in out["reason"]
    assert out["overall"] is None


def test_no_lookahead_time_split():
    rows = _rows(20, {"1000": False})
    out = layered_calibration(rows, min_fit=5, min_oos=3)
    dates = sorted({r["trade_date"] for r in rows})
    assert out["cut_date"] == dates[int(len(dates) * 0.66)]
    assert out["fit_samples"] + out["oos_samples"] == out["samples"]
    assert out["fit_dates"] + out["oos_dates"] == out["trading_days"]
    assert all(r["trade_date"] < out["cut_date"] for r in rows
               if r["trade_date"] < out["cut_date"])
    assert out["method"].endswith("no_lookahead")


def test_adopts_only_layers_with_oos_gain():
    """窄层放大在 IS/OOS 都改善 → 采纳；已准确层保持 1.0。"""
    rows = _rows(20, {"1000": True, "1400": False})
    out = layered_calibration(rows, min_fit=5, min_oos=3)
    assert out["applied"] is True
    assert set(out["adopted"]) == {"1000"}
    assert out["adopted"]["1000"] > 1.0
    assert out["overall"]["delta"]["loss"] < 0
    by_key = {x["key"]: x for x in out["layers"]}
    assert by_key["1000"]["adopted"] is True
    assert by_key["1400"]["adopted"] is False
    assert by_key["1400"]["best_scale"] == 1.0
    assert "已收敛" in by_key["1400"]["regime_hint"]


def test_layers_with_negative_oos_gain_are_not_adopted():
    """拟合期选出放大、但 OOS 恶化的层必须退回 1.0（时间切分护栏生效）。"""
    rows: List[Dict[str, Any]] = []
    for d in range(1, 21):
        rows.append(_row(d, "1000", narrow=True, code="600001"))   # IS/OOS 都窄
        # 1100：拟合期窄（会选出放大），OOS 期已准确（放大必然恶化）
        rows.append(_row(d, "1100", narrow=(d <= 13), code="600002"))
    out = layered_calibration(rows, min_fit=5, min_oos=3)
    assert out["applied"] is True
    assert set(out["adopted"]) == {"1000"}
    by_key = {x["key"]: x for x in out["layers"]}
    assert by_key["1100"]["best_scale"] > 1.0
    assert by_key["1100"]["oos_gain"] < 0
    assert by_key["1100"]["adopted"] is False


def test_overall_guard_rejects_cherry_picked_layers():
    """单层 OOS 通过但整体 OOS 未改善 → 全部回退，杜绝挑好看层调参。"""
    kept, rejected, reason = _apply_overall_guard(
        {"1000": 1.3}, {"delta": {"loss": 0.4}}, 0.5)
    assert kept == {} and rejected == {"1000": 1.3}
    assert reason and "整体护栏" in reason
    # 整体显著改善时不回退
    kept, rejected, reason = _apply_overall_guard(
        {"1000": 1.3}, {"delta": {"loss": -3.2}}, 0.5)
    assert kept == {"1000": 1.3} and rejected == {} and reason is None


def test_regime_hint_classification():
    assert "已收敛" in _regime_hint({"hi_signed_pct": 0.1, "lo_signed_pct": -0.1})
    assert "中枢平移" in _regime_hint(
        {"hi_signed_pct": 1.0, "lo_signed_pct": 0.8, "both_positive_pct": 42.0})
    assert "互斥" in _regime_hint(
        {"hi_signed_pct": 2.0, "lo_signed_pct": -2.5, "both_positive_pct": 4.0})
    assert "偏窄" in _regime_hint(
        {"hi_signed_pct": -1.0, "lo_signed_pct": 1.0, "both_positive_pct": 0.0})


def test_loss_is_threshold_oriented():
    """loss = 包络缺口 + 高低 MAPE 超额，达标样本 loss 为 0。"""
    m = _layer_metrics([_row(1, "1400", narrow=False)], 1.0)
    assert m["loss"] == 0.0
    assert m["cover_pct"] == 100.0
    assert m["high_low_mape_pct"] < STANDARDS.high_low_mape_pct_max
