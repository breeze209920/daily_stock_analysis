# -*- coding: utf-8 -*-
"""影子权重真实收益验证的隔离单测（纯函数，零 I/O）。"""
from __future__ import annotations

from src.quant_lab.shadow_validation import validate_shadow_on_returns

PROD = {"trend": 0.35, "momentum": 0.30, "volume": 0.20, "volatility": 0.15}
SHADOW = {"trend": 0.352172, "momentum": 0.301927, "volume": 0.197263, "volatility": 0.148637}
# 构造：momentum 与收益强正相关，其余维度与收益无关 → 提高 momentum 权重应提升 IC。
SAMPLES = [
    {"scores": {"trend": 50.0, "momentum": m, "volume": 50.0, "volatility": 50.0},
     "next_return_pct": (m - 50.0) * 0.5}
    for m in range(10, 95, 5)
]


def test_validation_returns_ic_for_both_weights():
    result = validate_shadow_on_returns(SAMPLES, PROD, SHADOW)
    assert result["samples_valid"] == len(SAMPLES)
    assert result["production_ic"] is not None
    assert result["shadow_ic"] is not None
    assert result["ic_delta"] == round(result["shadow_ic"] - result["production_ic"], 4)
    assert result["verdict"] in {"shadow_better", "production_better", "tie"}
    assert result["weights_written"] is False
    assert result["production_weights_untouched"] is True


def test_validation_prefers_weight_with_more_momentum():
    # momentum 与收益正相关、volume 负相关；压低 volume 提 momentum 应提升 IC。
    momentum_only = {"trend": 0.05, "momentum": 0.80, "volume": 0.05, "volatility": 0.10}
    volume_only = {"trend": 0.05, "momentum": 0.05, "volume": 0.80, "volatility": 0.10}
    samples = [
        {
            "scores": {"trend": 50.0, "momentum": float(m), "volume": float(95 - m), "volatility": 50.0},
            "next_return_pct": (m - 50.0) * 0.5,
        }
        for m in range(10, 95, 5)
    ]
    result = validate_shadow_on_returns(samples, volume_only, momentum_only)
    assert result["verdict"] == "shadow_better"
    assert result["shadow_ic"] > result["production_ic"]


def test_validation_skips_bad_samples_and_degrades():
    dirty = SAMPLES + [
        {"scores": {"trend": 1}, "next_return_pct": 5.0},  # 四维不齐
        {"scores": SAMPLES[0]["scores"], "next_return_pct": "bad"},  # 收益非法
    ]
    result = validate_shadow_on_returns(dirty, PROD, SHADOW)
    assert result["samples_valid"] == len(SAMPLES)  # 脏样本被跳过

    # 样本不足 → IC None、verdict 不确定（不伪造 0）
    tiny = validate_shadow_on_returns(SAMPLES[:2], PROD, SHADOW)
    assert tiny["production_ic"] is None and tiny["shadow_ic"] is None
    assert tiny["verdict"] == "inconclusive"


def test_tiny_ic_difference_is_tie_not_shadow_better():
    """回归：+0.0003 这类噪声不得被判为 shadow_better（避免虚假的'更准'结论）。"""
    from src.quant_lab.shadow_validation import MIN_IC_DELTA

    nearly_same = dict(SHADOW)
    result = validate_shadow_on_returns(SAMPLES, PROD, nearly_same, min_delta=MIN_IC_DELTA)
    assert result["verdict"] == "tie"
    # 极小差异即便方向为正也应归为 tie
    assert abs(result["ic_delta"]) < MIN_IC_DELTA
