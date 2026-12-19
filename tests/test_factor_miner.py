# -*- coding: utf-8 -*-
"""因子自动挖掘流水线测试（factor_miner）。

覆盖：数据契约、方向对齐、时间切分防过拟合、诚实降级、纯只读护栏、幂等。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.quant_lab.factor_miner import (
    FactorMetric,
    MiningReport,
    mine_factors,
    top_factors,
)


def _make_panels(n: int = 90, seed: int = 7, n_codes: int = 6) -> dict:
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2026-01-01", periods=n).strftime("%Y-%m-%d")
    panels: dict = {}
    for i in range(n_codes):
        code = f"00000{i}"
        close = 20 + np.cumsum(rng.normal(0, 0.3, n))
        close = np.abs(close) + 3
        panels[code] = pd.DataFrame(
            {
                "open": close + rng.normal(0, 0.1, n),
                "high": close + np.abs(rng.normal(0, 0.3, n)),
                "low": close - np.abs(rng.normal(0, 0.3, n)),
                "close": close,
                "vol": rng.integers(1e3, 9e3, n).astype(float),
                "amount": rng.uniform(1e4, 1e5, n),
            },
            index=pd.Index(dates, name="trade_date"),
        )
    return panels


class _FakeFactor:
    def __init__(self, name, direction, compute_func, *, data_source="daily", required_fields=("close",)):
        self.name = name
        self.direction = direction
        self.compute_func = compute_func
        self.data_source = data_source
        self.required_fields = list(required_fields)


class _FakeLibrary:
    def __init__(self, factors):
        self._factors = factors

    def all(self):
        return list(self._factors)


# ---------------------------------------------------------------- 基础契约


def test_empty_input_returns_empty_report():
    rep = mine_factors({}, periods=(1,))
    assert rep.factors_evaluated == 0
    assert rep.codes == 0
    assert rep.leaderboard() == []
    assert "close 面板不足" in " ".join(rep.errors)


def test_single_code_is_rejected():
    panels = _make_panels(n_codes=1)
    rep = mine_factors(panels, periods=(1,))
    assert rep.codes == 0
    assert rep.leaderboard() == []


def test_invalid_periods_are_dropped():
    rep = mine_factors(_make_panels(), periods=(0, -1))
    assert rep.periods == ()
    assert "无有效前瞻周期" in rep.errors


def test_report_counts_and_readonly_flags():
    rep = mine_factors(_make_panels(), periods=(1, 5))
    s = rep.summary()
    assert s["factors_evaluated"] > 0
    assert s["codes"] == 6
    assert s["bars"] == 90
    assert s["readonly"] is True
    assert s["production_weights_untouched"] is True


# ---------------------------------------------------------------- 方向对齐


def test_direction_alignment_flips_desc_factor():
    """desc 因子的 aligned_rank_ic 必须等于 rank_ic_mean 的相反数。"""
    panels = _make_panels()
    fake = _FakeLibrary(
        [
            _FakeFactor("low_is_good", "desc", lambda df: -df["close"]),
        ]
    )
    rep = mine_factors(panels, periods=(1,), library=fake)
    metric = rep.metrics[0]
    assert metric.direction == "desc"
    assert metric.aligned_rank_ic == pytest.approx(-metric.rank_ic_mean)


def test_asc_factor_alignment_identity():
    panels = _make_panels()
    fake = _FakeLibrary([_FakeFactor("high_is_good", "asc", lambda df: df["close"])])
    rep = mine_factors(panels, periods=(1,), library=fake)
    assert rep.metrics[0].aligned_rank_ic == pytest.approx(rep.metrics[0].rank_ic_mean)


# ---------------------------------------------------------------- 诚实降级


def test_broken_factor_is_skipped_not_crashing():
    def boom(df):
        raise RuntimeError("bad factor")

    panels = _make_panels()
    good = _FakeFactor("good", "asc", lambda df: df["close"].pct_change(5))
    bad = _FakeFactor("bad", "asc", boom)
    rep = mine_factors(panels, periods=(1,), library=_FakeLibrary([good, bad]), min_periods=10)
    # 因子值全异常的因子在组装阶段即被跳过（计入 skipped），不应污染 evaluated。
    assert rep.factors_evaluated == 1
    assert rep.factors_skipped == 1
    assert any("bad" in e for e in rep.errors)


def test_missing_required_field_is_skipped():
    panels = _make_panels()
    factor = _FakeFactor("need_amount", "asc", lambda df: df["amount"], required_fields=("amount",))
    # 删掉 amount 列 -> 因子无可用值
    panels = {c: df.drop(columns=["amount"]) for c, df in panels.items()}
    rep = mine_factors(panels, periods=(1,), library=_FakeLibrary([factor]))
    assert rep.factors_skipped == 1
    assert any("need_amount" in e for e in rep.errors)


def test_eval_exception_is_caught(monkeypatch):
    panels = _make_panels()
    fake = _FakeLibrary([_FakeFactor("f", "asc", lambda df: df["close"])])

    def boom(*args, **kwargs):
        raise ValueError("eval down")

    monkeypatch.setattr("src.quant_lab.factor_miner.evaluate_factor", boom)
    rep = mine_factors(panels, periods=(1,), library=fake)
    assert rep.metrics[0].verdict == "error"
    assert "eval down" in rep.metrics[0].reason


# ---------------------------------------------------------------- 防过拟合


def test_split_flags_unstable_when_signs_disagree():
    """训练/验证 RankIC 反号的因子必须判 unstable/weak，不得 usable（直接锁定裁决逻辑）。"""
    from src.quant_lab.factor_miner import _judge

    # asc 因子：训练段 RankIC 正、验证段负，方向与阈值均达标，但切分反号 -> 不得 usable。
    metric = FactorMetric(
        "flip", 1, direction="asc",
        rank_ic_mean=0.05, aligned_rank_ic=0.05, n_periods=60,
        train_rank_ic=0.08, valid_rank_ic=-0.06,
    )
    _judge(metric, min_ic=0.02, min_periods=20, split_date="2026-04-01")
    assert metric.verdict == "weak"
    assert metric.stable is False
    assert "切分不稳定" in metric.reason

    # desc 因子：符号约定相反，同号Positive才稳定。
    metric_desc = FactorMetric(
        "flip_desc", 1, direction="desc",
        rank_ic_mean=-0.05, aligned_rank_ic=0.05, n_periods=60,
        train_rank_ic=-0.08, valid_rank_ic=0.06,
    )
    _judge(metric_desc, min_ic=0.02, min_periods=20, split_date="2026-04-01")
    assert metric_desc.verdict == "weak"
    assert metric_desc.stable is False


def test_no_split_marks_stable():
    panels = _make_panels()
    fake = _FakeLibrary([_FakeFactor("f", "asc", lambda df: df["close"].pct_change(3))])
    rep = mine_factors(panels, periods=(1,), library=fake, split_date="", min_periods=5, min_ic=0.0)
    metric = rep.metrics[0]
    if metric.verdict != "insufficient":
        assert metric.stable is True


def test_low_ic_factor_is_weak():
    # 需要 >= min_cross_section 只股票才能形成有效截面，否则应判 insufficient。
    panels = _make_panels(seed=99, n_codes=6)
    fake = _FakeLibrary([_FakeFactor("f", "asc", lambda df: df["close"])])
    rep = mine_factors(panels, periods=(1,), library=fake, min_ic=0.99)
    assert rep.metrics[0].verdict == "weak"
    assert "未达阈值" in rep.metrics[0].reason


def test_too_few_codes_is_insufficient():
    panels = _make_panels(seed=99, n_codes=3)
    fake = _FakeLibrary([_FakeFactor("f", "asc", lambda df: df["close"])])
    rep = mine_factors(panels, periods=(1,), library=fake, min_ic=0.99)
    assert rep.metrics[0].verdict == "insufficient"


# ---------------------------------------------------------------- 榜单与只读


def test_leaderboard_sorted_and_filters_bad():
    rep = MiningReport(
        metrics=[
            FactorMetric("good", 1, aligned_rank_ic=0.1, verdict="usable", stable=True),
            FactorMetric("error", 1, aligned_rank_ic=9.0, verdict="error"),
            FactorMetric("weak", 1, aligned_rank_ic=0.05, verdict="weak", stable=True),
            FactorMetric("mid", 1, aligned_rank_ic=0.08, verdict="usable", stable=True),
        ]
    )
    board = rep.leaderboard()
    assert [m.name for m in board] == ["good", "mid", "weak"]
    assert [m.name for m in rep.leaderboard(usable_only=True)] == ["good", "mid"]


def test_top_factors_returns_serializable_dicts():
    panels = _make_panels()
    rep = mine_factors(panels, periods=(1,))
    rows = top_factors(rep, top_k=3, usable_only=False)
    assert len(rows) <= 3
    for row in rows:
        assert set(["name", "period", "verdict", "readonly"]).issubset(row) or "name" in row
        assert isinstance(row["name"], str)


def test_result_is_deterministic():
    panels = _make_panels()
    a = mine_factors(panels, periods=(1, 5)).summary()
    b = mine_factors(panels, periods=(1, 5)).summary()
    assert a["top"] == b["top"]
    assert a["ranked"] == b["ranked"]


def test_no_production_weight_file_created(tmp_path, monkeypatch):
    """流水线运行不得创建/写入任何权重文件（结构性只读护栏）。"""
    import src.quant_lab.factor_miner as fm

    sentinel = tmp_path / "strength_weights.json"
    monkeypatch.setattr(fm, "__file__", str(tmp_path / "factor_miner.py"))
    mine_factors(_make_panels(), periods=(1,))
    assert not sentinel.exists()


def test_metric_strength_penalizes_unstable():
    stable = FactorMetric("a", 1, aligned_rank_ic=0.1, verdict="usable", stable=True)
    unstable = FactorMetric("b", 1, aligned_rank_ic=0.1, verdict="weak", stable=False)
    assert stable.strength > unstable.strength
