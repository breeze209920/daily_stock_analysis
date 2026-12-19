# -*- coding: utf-8 -*-
"""因子榜 → 影子权重 → 真实收益 A/B 对照 的单元测试。

覆盖：映射规则 / 证据聚合 / 权重生成降级 / 零 I/O / A/B 裁决复用 /
只读护栏 / 账本幂等 / 确定性。所有测试离线、确定性，不碰生产权重文件。
"""
from __future__ import annotations

import inspect

import pytest

from src.quant_lab import factor_shadow_ab as m
from src.quant_lab.strength import DIMENSIONS, MAX_WEIGHT, MIN_WEIGHT, DEFAULT_WEIGHTS

PROD = dict(DEFAULT_WEIGHTS)


def _board(*rows):
    """构造榜单行：name, verdict, aligned_ic, stable。"""
    return [
        {"name": n, "verdict": v, "aligned_rank_ic": ic, "stable": s}
        for n, v, ic, s in rows
    ]


# ---------------------------------------------------------------------------
# 映射规则
# ---------------------------------------------------------------------------
def test_mapping_semantic_factors():
    assert m.map_factor_to_dimension("momentum_60d") == "momentum"
    assert m.map_factor_to_dimension("volatility_20d") == "volatility"
    assert m.map_factor_to_dimension("turnover_category_factor") == "volume"
    assert m.map_factor_to_dimension("ma_deviation_20") == "trend"


def test_mapping_skips_fundamentals_and_unknown():
    for name in ["pe_ttm", "pb", "roe", "total_mv", "unknown_x", "", None]:
        assert m.map_factor_to_dimension(name) is None


def test_mapping_extra_override_and_validation():
    assert m.map_factor_to_dimension("alpha084", extra={"alpha084": "momentum"}) == "momentum"
    # 非法维度值一律 None（防止污染证据）
    assert m.map_factor_to_dimension("x", extra={"x": "not_a_dim"}) is None


# ---------------------------------------------------------------------------
# 证据聚合
# ---------------------------------------------------------------------------
def test_evidence_weak_factors_half_weighted():
    board = _board(
        ("momentum_5d", "usable", 0.10, True),
        ("momentum_20d", "weak", 0.08, False),  # 0.08*0.5=0.04
    )
    ev = m.aggregate_dimension_evidence(board)
    assert ev["momentum"]["n"] == 2
    # 两值 [0.10, 0.04] 的中位数
    assert ev["momentum"]["ic"] == pytest.approx(0.07, abs=1e-6)
    assert set(ev["momentum"]["factors"]) == {"momentum_5d", "momentum_20d"}


def test_evidence_filters_low_ic_and_error():
    board = _board(
        ("momentum_5d", "usable", 0.01, True),   # 低于 min_ic
        ("momentum_20d", "error", 0.50, True),   # 错误裁决
        ("volatility_20d", "usable", 0.06, True),
    )
    ev = m.aggregate_dimension_evidence(board)
    assert "momentum" not in ev
    assert ev["volatility"]["n"] == 1


def test_evidence_uses_median_against_outlier():
    board = _board(
        ("momentum_5d", "usable", 0.10, True),
        ("momentum_20d", "usable", 0.11, True),
        ("momentum_60d", "usable", 0.90, True),  # 异常大值
    )
    ev = m.aggregate_dimension_evidence(board)
    assert ev["momentum"]["ic"] == pytest.approx(0.11, abs=1e-6)


# ---------------------------------------------------------------------------
# 权重生成与降级
# ---------------------------------------------------------------------------
def test_build_insufficient_when_coverage_low():
    board = _board(("momentum_5d", "usable", 0.20, True))  # 仅 1 维
    p = m.build_shadow_weights(board, PROD)
    assert p["verdict"] == "insufficient"
    assert p["shadow_weights"] == PROD
    assert p["no_change"] is True
    assert p["production_weights_untouched"] is True


def test_build_shadow_ready_and_bounded():
    board = _board(
        ("momentum_60d", "usable", 0.15, True),
        ("volatility_60d", "usable", 0.15, True),
    )
    p = m.build_shadow_weights(board, PROD)
    assert p["verdict"] == "shadow_ready"
    assert p["coverage"] == 2
    assert set(p["shadow_weights"]) == set(DIMENSIONS)
    assert sum(p["shadow_weights"].values()) == pytest.approx(1.0, abs=1e-5)
    for dim in DIMENSIONS:
        assert MIN_WEIGHT <= p["shadow_weights"][dim] <= MAX_WEIGHT


def test_build_evidence_direction_lifts_weighted_dimension():
    # 动量证据强 → 影子动量权重应高于生产；波动证据弱 → 波动权重应低于强动量的相对位置
    board = _board(
        ("momentum_60d", "usable", 0.15, True),
        ("volatility_60d", "usable", 0.05, True),
    )
    p = m.build_shadow_weights(board, PROD)
    assert p["shadow_weights"]["momentum"] > PROD["momentum"]
    assert p["shadow_weights"]["volatility"] < PROD["volatility"]


def test_build_tilt_zero_keeps_production():
    board = _board(
        ("momentum_60d", "usable", 0.15, True),
        ("volatility_60d", "usable", 0.15, True),
    )
    p = m.build_shadow_weights(board, PROD, tilt=0.0)
    assert p["no_change"] is True
    assert p["shadow_weights"] == PROD


def test_build_is_deterministic():
    board = _board(
        ("momentum_60d", "usable", 0.12, True),
        ("volatility_60d", "usable", 0.09, True),
    )
    p1 = m.build_shadow_weights(board, PROD)
    p2 = m.build_shadow_weights(board, PROD)
    assert p1["shadow_weights"] == p2["shadow_weights"]


# ---------------------------------------------------------------------------
# A/B 裁决复用 + 端到端编排
# ---------------------------------------------------------------------------
def test_ab_compare_reuses_real_return_verdict():
    # 构造四维分样品：trend 高分与收益强相关；用影子把 trend 拉满。
    samples = [
        {"scores": {"trend": t, "momentum": 50, "volume": 50, "volatility": 50},
         "next_return_pct": float(t) * 0.5}
        for t in range(10, 91, 10)
    ]
    shadow = {"trend": 0.60, "momentum": 0.15, "volume": 0.10, "volatility": 0.15}
    out = m.ab_compare(shadow, PROD, samples)
    assert out["validate"]["samples_valid"] == len(samples)
    assert out["validate"]["verdict"] in {"shadow_better", "production_better", "tie", "inconclusive"}
    assert out["weights_written"] is False
    assert out["score_delta_stats"]["scored_samples"] == len(samples)


def test_shadow_report_end_to_end_readonly():
    board = _board(
        ("momentum_60d", "usable", 0.15, True),
        ("volatility_60d", "usable", 0.12, True),
    )
    samples = [
        {"scores": {"trend": 60, "momentum": t, "volume": 50, "volatility": 50},
         "next_return_pct": float(t) * 0.3}
        for t in range(20, 81, 10)
    ]
    rep = m.shadow_report(board, samples, PROD)
    assert rep["applied"] is False
    assert rep["dry_run"] is True
    assert rep["weights_written"] is False
    assert rep["production_weights_untouched"] is True
    assert "final_verdict" in rep
    assert "proposal" in rep and "comparison" in rep


# ---------------------------------------------------------------------------
# 只读护栏
# ---------------------------------------------------------------------------
def test_module_does_not_import_save_weights():
    src = inspect.getsource(m)
    assert "import save_weights" not in src
    assert "from src.quant_lab.strength import save_weights" not in src


def test_no_pure_function_writes_files(tmp_path, monkeypatch):
    """纯函数核心不得触碰任何文件；把 state_dir 指到临时目录后调用，目录仍为空。"""
    monkeypatch.setattr(m, "state_dir", lambda: tmp_path)
    board = _board(
        ("momentum_60d", "usable", 0.15, True),
        ("volatility_60d", "usable", 0.12, True),
    )
    samples = [
        {"scores": {"trend": 60, "momentum": 50, "volume": 50, "volatility": 50},
         "next_return_pct": 1.0}
    ]
    m.build_shadow_weights(board, PROD)
    m.ab_compare(PROD, PROD, samples)
    m.shadow_report(board, samples, PROD)
    assert list(tmp_path.iterdir()) == []


# ---------------------------------------------------------------------------
# 账本：默认 dry_run + 显式 append + 幂等
# ---------------------------------------------------------------------------
def test_ledger_default_dry_run(tmp_path):
    ledger = m.FactorShadowLedger(tmp_path / "ab.jsonl")
    report = {"final_verdict": "tie", "proposal": {"verdict": "shadow_ready"}, "comparison": {}}
    out = ledger.record(report)  # 默认 dry_run
    assert out["appended"] is False
    assert out["dry_run"] is True
    assert not (tmp_path / "ab.jsonl").exists()


def test_ledger_append_and_idempotent(tmp_path):
    ledger = m.FactorShadowLedger(tmp_path / "ab.jsonl")
    report = {
        "final_verdict": "shadow_better",
        "proposal": {
            "verdict": "shadow_ready",
            "shadow_weights": {"trend": 0.3, "momentum": 0.3, "volume": 0.2, "volatility": 0.2},
            "no_change": False,
        },
        "comparison": {"validate": {"samples_valid": 10, "verdict": "shadow_better"}},
    }
    first = ledger.record(report, dry_run=False)
    second = ledger.record(report, dry_run=False)
    assert first["appended"] is True
    assert second["appended"] is False  # 幂等
    assert ledger.summary()["records"] == 1
    assert ledger.summary()["shadow_changed_records"] == 1
